<?php
defined( 'ABSPATH' ) || exit;

/** Ganchos de WordPress del lado público: 402 a agentes, muro opcional para personas, caché segura, REST y bloque. */
class Peaje402_Plugin {
	const OPTION         = 'peaje402_settings';
	const SECRET_OPTION  = 'peaje402_site_secret';
	const PRICE_META     = '_peaje402_price';
	const READER_COOKIE  = 'peaje402_reader';
	const PENDING_COOKIE = 'peaje402_pending';
	const CUT_MARKER     = '<!--peaje402-corte-->';

	/** @var self|null */
	private static $instance;
	/** @var bool Mientras armamos el Markdown para un agente, el muro de personas no aplica. */
	private $rendering_full = false;

	public static function instance() {
		if ( ! self::$instance ) {
			self::$instance = new self();
		}
		return self::$instance;
	}

	public static function defaults() {
		return array(
			'api_url'            => defined( 'PEAJE402_API_URL' ) ? PEAJE402_API_URL : '',
			'public_api_url'     => defined( 'PEAJE402_PUBLIC_API_URL' ) ? PEAJE402_PUBLIC_API_URL : '',
			'site_id'            => '',
			'webhook_url'        => '',
			'webhook_configured' => false,
			'mode'               => 'bots',   // bots = solo agentes pagan | all = también personas
			'price_cents'        => 500,
			'topup_cents'        => 1000,
			'cut_paragraphs'     => 2,
			'agents'             => implode( "\n", Peaje402_Detector::DEFAULT_AGENTS ),
			'free'               => implode( "\n", Peaje402_Detector::DEFAULT_FREE ),
		);
	}

	public static function settings() {
		$saved = get_option( self::OPTION, array() );
		return array_merge( self::defaults(), is_array( $saved ) ? $saved : array() );
	}

	public static function backend( array $s = null ) {
		$s = $s ? $s : self::settings();
		return new Peaje402_Backend(
			$s['api_url'],
			$s['site_id'],
			(string) get_option( self::SECRET_OPTION, '' ),
			new Peaje402_WP_Transport()
		);
	}

	public static function detector( array $s ) {
		return new Peaje402_Detector( Peaje402_Detector::parse_list( $s['agents'] ), Peaje402_Detector::parse_list( $s['free'] ) );
	}

	/** Precio del artículo en centavos. Meta vacío = precio por defecto; "0" = gratis. */
	public static function price_for( $post_id, array $s = null ) {
		$s = $s ? $s : self::settings();
		if ( ! in_array( get_post_type( $post_id ), self::post_types(), true ) ) {
			return 0;
		}
		$meta = get_post_meta( $post_id, self::PRICE_META, true );
		if ( '' === $meta || false === $meta ) {
			return (int) $s['price_cents'];
		}
		$cents = Peaje402_Money::to_cents( $meta );
		return null === $cents ? (int) $s['price_cents'] : $cents;
	}

	public static function post_types() {
		return (array) apply_filters( 'peaje402_post_types', array( 'post' ) );
	}

	public function boot() {
		add_action( 'template_redirect', array( $this, 'maybe_gate_agent' ), 0 );
		add_filter( 'wp_headers', array( $this, 'add_cache_separation_headers' ), 20 );
		add_filter( 'the_content', array( $this, 'maybe_cut_for_people' ), 20 );
		foreach ( self::post_types() as $type ) {
			add_filter( 'rest_prepare_' . $type, array( $this, 'protect_rest' ), 10, 3 );
		}
		add_filter( 'the_content_feed', array( $this, 'protect_feed' ), 99 );
		add_filter( 'the_excerpt_rss', array( $this, 'protect_feed' ), 99 );
		add_filter( 'the_excerpt_embed', array( $this, 'protect_feed' ), 99 );
		// Archivos, búsqueda y portada: a un agente solo se le entrega el resumen de los artículos de pago.
		add_filter( 'get_the_excerpt', array( $this, 'protect_listing_excerpt' ), 99, 2 );
		add_filter( 'the_content', array( $this, 'protect_listing_content' ), 98 );
		add_action( 'rest_api_init', array( $this, 'routes' ) );
		add_action( 'parse_request', array( $this, 'maybe_well_known' ), 0 );
		add_action( 'init', array( $this, 'register_block' ) );
		add_action( 'init', array( $this, 'register_meta' ) );
		add_action( 'wp_enqueue_scripts', array( $this, 'assets' ) );
	}

	// ----------------------------------------------------------------- agentes

	/** Evita que una caché HTTP sirva HTML humano a un agente de IA o viceversa. */
	public function add_cache_separation_headers( $headers ) {
		if ( ! is_singular( self::post_types() ) ) {
			return $headers;
		}
		$post = get_queried_object();
		if ( ! $post instanceof WP_Post || self::price_for( $post->ID ) <= 0 ) {
			return $headers;
		}
		$existing = isset( $headers['Vary'] ) ? (string) $headers['Vary'] : '';
		$tokens   = array_filter( array_map( 'trim', explode( ',', $existing ) ) );
		foreach ( array( 'User-Agent', 'Accept', 'Authorization' ) as $need ) {
			if ( ! in_array( $need, $tokens, true ) ) {
				$tokens[] = $need;
			}
		}
		$headers['Vary'] = implode( ', ', $tokens );
		return $headers;
	}

	public function maybe_gate_agent() {
		if ( ! is_singular( self::post_types() ) || is_preview() ) {
			return;
		}
		$post = get_queried_object();
		if ( ! $post instanceof WP_Post || 'publish' !== $post->post_status || post_password_required( $post ) ) {
			return;
		}
		// Solo quien puede editar ESTE artículo lo ve sin peaje (no cualquier usuario con edit_posts).
		if ( current_user_can( 'edit_post', $post->ID ) ) {
			return;
		}
		$s    = self::settings();
		$gate = new Peaje402_Gate(
			self::detector( $s ),
			self::backend( $s ),
			array(
				'site_id'            => $s['site_id'],
				'api_url'            => $s['api_url'],
				'public_api_url'     => ! empty( $s['public_api_url'] ) ? $s['public_api_url'] : $s['api_url'],
				'pocket_topup_cents' => (int) $s['topup_cents'],
			)
		);
		$response = $gate->handle( self::request_headers(), $this->post_info( $post, $s ) );
		if ( null === $response ) {
			return;
		}
		if ( ! defined( 'DONOTCACHEPAGE' ) ) {
			define( 'DONOTCACHEPAGE', true ); // Evita que plugins de caché guarden 402 o Markdown pagado.
		}
		status_header( $response['status'] );
		foreach ( $response['headers'] as $name => $value ) {
			header( $name . ': ' . str_replace( array( "\r", "\n" ), '', (string) $value ) );
		}
		echo $response['body']; // phpcs:ignore WordPress.Security.EscapeOutput -- JSON o Markdown con su Content-Type.
		exit;
	}

	private function post_info( WP_Post $post, array $s ) {
		$self = $this;
		return array(
			'id'          => (string) $post->ID,
			'title'       => html_entity_decode( get_the_title( $post ), ENT_QUOTES, 'UTF-8' ),
			'url'         => get_permalink( $post ),
			'summary'     => Peaje402_Markdown::summary( has_excerpt( $post ) ? $post->post_excerpt : $post->post_content ),
			'price_cents' => self::price_for( $post->ID, $s ),
			'markdown'    => function () use ( $self, $post ) {
				return $self->full_markdown( $post );
			},
		);
	}

	public function full_markdown( WP_Post $post ) {
		$this->rendering_full = true;
		$GLOBALS['post']      = $post; // phpcs:ignore WordPress.WP.GlobalVariablesOverride
		setup_postdata( $post );
		$html = apply_filters( 'the_content', $post->post_content );
		wp_reset_postdata();
		$this->rendering_full = false;
		return Peaje402_Markdown::from_html( str_replace( self::CUT_MARKER, '', $html ) );
	}

	public static function request_headers() {
		$headers = array();
		if ( function_exists( 'getallheaders' ) ) {
			$all = getallheaders();
			if ( is_array( $all ) ) {
				foreach ( $all as $k => $v ) {
					$headers[ strtolower( (string) $k ) ] = wp_unslash( (string) $v );
				}
			}
		}
		foreach ( $_SERVER as $key => $value ) { // phpcs:ignore WordPress.Security.ValidatedSanitizedInput
			if ( 0 === strpos( $key, 'HTTP_' ) ) {
				$name = strtolower( str_replace( '_', '-', substr( $key, 5 ) ) );
				if ( ! isset( $headers[ $name ] ) || '' === $headers[ $name ] ) {
					$headers[ $name ] = wp_unslash( $value );
				}
			}
		}
		// Algunos servidores (Apache + PHP-FPM / mod_rewrite) esconden Authorization.
		if ( empty( $headers['authorization'] ) && ! empty( $_SERVER['REDIRECT_HTTP_AUTHORIZATION'] ) ) {
			$headers['authorization'] = wp_unslash( $_SERVER['REDIRECT_HTTP_AUTHORIZATION'] ); // phpcs:ignore
		}
		return $headers;
	}

	/** La API REST y los feeds no deben regalar el texto que en la página se cobra a agentes. */
	public function protect_rest( $response, $post, $request ) {
		if ( self::price_for( $post->ID ) > 0 && ! current_user_can( 'edit_post', $post->ID ) ) {
			$data = $response->get_data();
			if ( isset( $data['content'] ) ) {
				$data['content']['rendered']  = '<p>' . esc_html( Peaje402_Markdown::summary( $post->post_content ) ) . '</p>';
				$data['content']['protected'] = true;
				if ( isset( $data['excerpt'] ) ) {
					$data['excerpt']['rendered'] = '<p>' . esc_html( Peaje402_Markdown::summary( $post->post_content ) ) . '</p>';
				}
				$data['peaje402']             = array(
					'price'    => Peaje402_Money::fmt( self::price_for( $post->ID ) ),
					'currency' => 'MXN',
					'scheme'   => Peaje402_X402::SCHEME,
					'url'      => get_permalink( $post ),
				);
				$response->set_data( $data );
			}
		}
		return $response;
	}

	public function protect_feed( $content ) {
		$post = get_post();
		if ( $post && self::price_for( $post->ID ) > 0 ) {
			return esc_html( Peaje402_Markdown::summary( $post->post_content ) );
		}
		return $content;
	}

	/** ¿La petición actual parece de un agente? (heurística cooperativa, igual que en el artículo). */
	private function is_agent_request() {
		static $memo = null;
		if ( null === $memo ) {
			$who  = self::detector( self::settings() )->classify( self::request_headers() );
			$memo = ! empty( $who['agent'] );
		}
		return $memo;
	}

	public function protect_listing_excerpt( $excerpt, $post = null ) {
		$post = get_post( $post );
		if ( is_singular() || ! $post || self::price_for( $post->ID ) <= 0 || current_user_can( 'edit_post', $post->ID ) ) {
			return $excerpt;
		}
		return $this->is_agent_request() ? Peaje402_Markdown::summary( $post->post_content ) : $excerpt;
	}

	public function protect_listing_content( $content ) {
		if ( $this->rendering_full || is_singular() || is_feed() ) {
			return $content;
		}
		$post = get_post();
		if ( ! $post || self::price_for( $post->ID ) <= 0 || current_user_can( 'edit_post', $post->ID ) ) {
			return $content;
		}
		return $this->is_agent_request() ? '<p>' . esc_html( Peaje402_Markdown::summary( $post->post_content ) ) . '</p>' : $content;
	}

	// ------------------------------------------------------------------ personas

	public function maybe_cut_for_people( $content ) {
		$s = self::settings();
		if ( $this->rendering_full || 'all' !== $s['mode'] || ! is_singular( self::post_types() ) || ! in_the_loop()
			|| ! is_main_query() || current_user_can( 'edit_post', get_the_ID() ) || empty( $s['site_id'] ) ) {
			return $content;
		}
		$post  = get_post();
		$price = $post ? self::price_for( $post->ID, $s ) : 0;
		if ( ! $price ) {
			return $content;
		}
		$key     = self::reader_key();
		$balance = null;
		if ( $key ) {
			$check = $this->reader_unlocked( $key, $post->ID );
			if ( $check['unlocked'] ) {
				return str_replace( self::CUT_MARKER, '', $content );
			}
			$balance = $check['balance'];
		}
		return self::cut( $content, (int) $s['cut_paragraphs'] ) . $this->paywall( $post, $price, (int) $s['topup_cents'], $balance );
	}

	/** Corta en el bloque "Corte de pago" o, si no hay, después de N párrafos. */
	public static function cut( $html, $paragraphs ) {
		$pos = strpos( $html, self::CUT_MARKER );
		if ( false !== $pos ) {
			return substr( $html, 0, $pos );
		}
		$offset = 0;
		for ( $i = 0; $i < max( 1, $paragraphs ); $i++ ) {
			$next = stripos( $html, '</p>', $offset );
			if ( false === $next ) {
				return $html;
			}
			$offset = $next + 4;
		}
		return substr( $html, 0, $offset );
	}

	private function reader_unlocked( $key, $post_id ) {
		$cache_key = 'peaje402_u_' . md5( $key . '|' . $post_id );
		if ( get_transient( $cache_key ) ) {
			return array( 'unlocked' => true, 'balance' => null );
		}
		$res = self::backend()->unlocked( $key, $post_id );
		$out = array(
			'unlocked' => ! empty( $res['data']['unlocked'] ),
			'balance'  => isset( $res['data']['balance'] ) ? Peaje402_Money::to_cents( $res['data']['balance'] ) : null,
		);
		if ( $out['unlocked'] ) {
			set_transient( $cache_key, 1, 10 * MINUTE_IN_SECONDS );
		}
		return $out;
	}

	private function paywall( WP_Post $post, $price, $topup, $balance ) {
		$has_balance = null !== $balance && $balance >= $price;
		ob_start();
		?>
		<div class="peaje402-paywall" id="peaje402" data-post="<?php echo esc_attr( $post->ID ); ?>"
			data-rest="<?php echo esc_url( rest_url( 'peaje402/v1/' ) ); ?>">
			<p class="peaje402-title"><?php echo esc_html( sprintf( 'Lee completo por %s', Peaje402_Money::human( $price ) ) ); ?></p>
			<?php if ( $has_balance ) : ?>
				<button type="button" class="peaje402-unlock"><?php echo esc_html( sprintf( 'Leer por %1$s · saldo %2$s', Peaje402_Money::human( $price ), Peaje402_Money::human( $balance ) ) ); ?></button>
			<?php else : ?>
				<form class="peaje402-topup">
					<label for="peaje402-phone">Tu celular (10 dígitos)</label>
					<input id="peaje402-phone" name="phone" type="tel" inputmode="numeric" autocomplete="tel-national" pattern="[0-9 ]{10,14}" required placeholder="81 1234 5678">
					<button type="submit"><?php echo esc_html( sprintf( 'Recargar %s con CoDi', Peaje402_Money::human( $topup ) ) ); ?></button>
				</form>
			<?php endif; ?>
			<p class="peaje402-status" role="status" aria-live="polite"></p>
			<p class="peaje402-fine">Te llega un cobro CoDi a tu app bancaria. Lo que sobre se queda como saldo para otros artículos de este sitio.</p>
		</div>
		<?php
		return (string) ob_get_clean();
	}

	public static function reader_key() {
		$key = isset( $_COOKIE[ self::READER_COOKIE ] ) ? sanitize_text_field( wp_unslash( $_COOKIE[ self::READER_COOKIE ] ) ) : '';
		return preg_match( '/^pk_reader_[A-Za-z0-9_-]{16,128}$/', $key ) ? $key : '';
	}

	public function assets() {
		if ( 'all' !== self::settings()['mode'] || ! is_singular( self::post_types() ) ) {
			return;
		}
		wp_enqueue_style( 'peaje402-reader', PEAJE402_URL . 'assets/reader.css', array(), PEAJE402_VERSION );
		wp_enqueue_script( 'peaje402-reader', PEAJE402_URL . 'assets/reader.js', array(), PEAJE402_VERSION, true );
	}

	// ---------------------------------------------------------------------- REST

	public function routes() {
		register_rest_route( 'peaje402/v1', '/reader/topup', array(
			'methods' => 'POST', 'callback' => array( $this, 'rest_topup' ), 'permission_callback' => array( $this, 'same_origin' ),
		) );
		register_rest_route( 'peaje402/v1', '/reader/topup/(?P<id>req_[0-9a-f]{28})', array(
			'methods' => 'GET', 'callback' => array( $this, 'rest_topup_status' ), 'permission_callback' => '__return_true',
		) );
		register_rest_route( 'peaje402/v1', '/discovery', array(
			'methods' => 'GET', 'callback' => array( $this, 'rest_discovery' ), 'permission_callback' => '__return_true',
		) );
		register_rest_route( 'peaje402/v1', '/reader/unlock', array(
			'methods' => 'POST', 'callback' => array( $this, 'rest_unlock' ), 'permission_callback' => array( $this, 'same_origin' ),
		) );
	}

	/**
	 * Documento de descubrimiento: cómo paga un agente en este sitio.
	 * Es el esquema propio de Peaje 402 (codi-prepaid), no un estándar global.
	 * No incluye secretos, llaves ni datos de lectores.
	 */
	public static function discovery_document( array $s = null ) {
		$s         = $s ? $s : self::settings();
		$connected = ! empty( $s['site_id'] ) && ! empty( $s['api_url'] );
		$announced = ! empty( $s['public_api_url'] ) ? $s['public_api_url'] : $s['api_url'];
		$api       = rtrim( (string) $announced, '/' );
		return array(
			'protocol'         => 'peaje402-codi-prepaid',
			'version'          => PEAJE402_VERSION,
			'note'             => 'Esquema propio de Peaje 402 sobre HTTP 402. No es un estándar global ni usa blockchain.',
			'connected'        => $connected,
			'site_id'          => $connected ? (string) $s['site_id'] : '',
			'currency'         => 'MXN',
			'humans'           => 'free',
			'default_price'    => Peaje402_Money::fmt( (int) $s['price_cents'] ),
			'pocket_topup'     => Peaje402_Money::fmt( (int) $s['topup_cents'] ),
			'payment_method'   => 'CoDi (push de cobro vía pey)',
			'formats'          => array( 'text/markdown', 'application/json' ),
			'price_header'     => 'crawler-price',
			'max_price_header' => 'crawler-max-price',
			'endpoints'        => $connected ? array(
				'signup'  => $api . '/agents',
				'request' => $api . '/agents/request',
				'grants'  => $api . '/agents/grants',
			) : new stdClass(),
			'rereads'          => 'Releer un artículo ya pagado por la misma cuenta es gratis.',
		);
	}

	public function rest_discovery() {
		$res = rest_ensure_response( self::discovery_document() );
		$res->header( 'Cache-Control', 'public, max-age=300' );
		return $res;
	}

	/** Sirve /.well-known/peaje402.json sin depender de reglas de reescritura. */
	public function maybe_well_known( $wp ) {
		$uri  = isset( $_SERVER['REQUEST_URI'] ) ? (string) wp_unslash( $_SERVER['REQUEST_URI'] ) : '';
		$path = (string) wp_parse_url( $uri, PHP_URL_PATH );
		$home = (string) wp_parse_url( home_url( '/' ), PHP_URL_PATH );
		if ( rtrim( $home, '/' ) . '/.well-known/peaje402.json' !== $path ) {
			return;
		}
		status_header( 200 );
		header( 'Content-Type: application/json; charset=utf-8' );
		header( 'Cache-Control: public, max-age=300' );
		header( 'X-Content-Type-Options: nosniff' );
		echo Peaje402_X402::json( self::discovery_document() ); // phpcs:ignore WordPress.Security.EscapeOutput
		exit;
	}

	/** Las cookies van con SameSite=Lax; además rechazamos POST de otro origen. */
	public function same_origin() {
		$origin = isset( $_SERVER['HTTP_ORIGIN'] ) ? esc_url_raw( wp_unslash( $_SERVER['HTTP_ORIGIN'] ) ) : '';
		if ( '' === $origin ) {
			return true;
		}
		return wp_parse_url( $origin, PHP_URL_HOST ) === wp_parse_url( home_url(), PHP_URL_HOST );
	}

	public function rest_topup( WP_REST_Request $req ) {
		$s = self::settings();
		if ( 'all' !== $s['mode'] ) {
			return new WP_Error( 'peaje402_disabled', 'El cobro a personas está apagado.', array( 'status' => 403 ) );
		}
		$ip_key = 'peaje402_ip_' . md5( isset( $_SERVER['REMOTE_ADDR'] ) ? sanitize_text_field( wp_unslash( $_SERVER['REMOTE_ADDR'] ) ) : '' );
		$count  = (int) get_transient( $ip_key );
		if ( $count >= 5 ) {
			return new WP_Error( 'peaje402_rate', 'Demasiados intentos. Prueba en un rato.', array( 'status' => 429 ) );
		}
		set_transient( $ip_key, $count + 1, HOUR_IN_SECONDS );

		$post_id = absint( $req->get_param( 'post_id' ) );
		$res     = self::backend( $s )->reader_request( (string) $req->get_param( 'phone' ), (int) $s['topup_cents'] );
		if ( 202 !== $res['status'] ) {
			$msg = isset( $res['data']['message'] ) ? sanitize_text_field( $res['data']['message'] ) : 'No pudimos mandar el cobro.';
			return new WP_Error( 'peaje402_backend', $msg, array( 'status' => $res['status'] ? $res['status'] : 503 ) );
		}
		$token = wp_generate_password( 32, false );
		set_transient( 'peaje402_req_' . $res['data']['request_id'], array( 'post_id' => $post_id, 'token' => wp_hash( $token ) ), 15 * MINUTE_IN_SECONDS );
		self::set_cookie( self::PENDING_COOKIE, $token, 15 * MINUTE_IN_SECONDS );
		return array( 'request_id' => $res['data']['request_id'], 'message' => sanitize_text_field( $res['data']['message'] ) );
	}

	public function rest_topup_status( WP_REST_Request $req ) {
		$id      = (string) $req['id'];
		$pending = get_transient( 'peaje402_req_' . $id );
		$token   = isset( $_COOKIE[ self::PENDING_COOKIE ] ) ? sanitize_text_field( wp_unslash( $_COOKIE[ self::PENDING_COOKIE ] ) ) : '';
		if ( ! is_array( $pending ) || ! hash_equals( $pending['token'], wp_hash( $token ) ) ) {
			return new WP_Error( 'peaje402_unknown', 'Solicitud desconocida.', array( 'status' => 404 ) );
		}
		$backend = self::backend();
		$res     = $backend->reader_request_status( $id );
		if ( 200 !== $res['status'] ) {
			return new WP_Error( 'peaje402_backend', 'No pudimos consultar el cobro.', array( 'status' => 503 ) );
		}
		$status = (string) $res['data']['status'];
		$out    = array( 'status' => $status, 'unlocked' => false );
		if ( ! empty( $res['data']['reader_key'] ) ) {
			$key = (string) $res['data']['reader_key'];
			self::set_cookie( self::READER_COOKIE, $key, 90 * DAY_IN_SECONDS );
			delete_transient( 'peaje402_req_' . $id );
			if ( $pending['post_id'] ) {
				$price           = self::price_for( $pending['post_id'] );
				$c               = $price ? $backend->charge( $key, $pending['post_id'], $price, null, get_the_title( $pending['post_id'] ) ) : null;
				$out['unlocked'] = $c && ! empty( $c['data']['ok'] );
			}
		}
		return $out;
	}

	public function rest_unlock( WP_REST_Request $req ) {
		$key     = self::reader_key();
		$post_id = absint( $req->get_param( 'post_id' ) );
		$price   = $post_id ? self::price_for( $post_id ) : 0;
		if ( ! $key || ! $price || 'publish' !== get_post_status( $post_id ) ) {
			return new WP_Error( 'peaje402_no_reader', 'Primero recarga tu saldo.', array( 'status' => 400 ) );
		}
		$res = self::backend()->charge( $key, $post_id, $price, null, get_the_title( $post_id ) );
		if ( 200 !== $res['status'] ) {
			return new WP_Error( 'peaje402_backend', 'No pudimos cobrar.', array( 'status' => 503 ) );
		}
		return array(
			'ok'      => ! empty( $res['data']['ok'] ),
			'reason'  => isset( $res['data']['reason'] ) ? $res['data']['reason'] : null,
			'balance' => isset( $res['data']['balance'] ) ? $res['data']['balance'] : null,
		);
	}

	private static function set_cookie( $name, $value, $ttl ) {
		setcookie( $name, $value, array(
			'expires'  => time() + $ttl,
			'path'     => COOKIEPATH ? COOKIEPATH : '/',
			'domain'   => COOKIE_DOMAIN,
			'secure'   => is_ssl(),
			'httponly' => true,
			'samesite' => 'Lax',
		) );
	}

	// ------------------------------------------------------- editor y bloque

	public function register_meta() {
		foreach ( self::post_types() as $type ) {
			register_post_meta( $type, self::PRICE_META, array(
				'type'              => 'string',
				'single'            => true,
				'show_in_rest'      => false,
				'sanitize_callback' => array( __CLASS__, 'sanitize_price' ),
				'auth_callback'     => function ( $allowed, $meta_key, $object_id ) {
					return current_user_can( 'edit_post', (int) $object_id );
				},
			) );
		}
	}

	public static function sanitize_price( $value ) {
		$value = trim( str_replace( array( '$', ',' ), '', (string) $value ) );
		return '' === $value ? '' : ( null === Peaje402_Money::to_cents( $value ) ? '' : $value );
	}

	public function register_block() {
		wp_register_script( 'peaje402-corte', PEAJE402_URL . 'blocks/corte/index.js',
			array( 'wp-blocks', 'wp-element', 'wp-block-editor' ), PEAJE402_VERSION, true );
		wp_register_style( 'peaje402-corte', PEAJE402_URL . 'blocks/corte/editor.css', array(), PEAJE402_VERSION );
		register_block_type( 'peaje402/corte', array(
			'editor_script'   => 'peaje402-corte',
			'editor_style'    => 'peaje402-corte',
			'render_callback' => function () {
				return self::CUT_MARKER;
			},
		) );
	}
}
