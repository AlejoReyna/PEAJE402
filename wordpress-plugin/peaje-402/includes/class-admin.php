<?php
defined( 'ABSPATH' ) || exit;

/** Asistente de 3 pasos, diagnóstico sin secretos, panel del creador y precio por artículo. */
class Peaje402_Admin {
	/** @var self|null */
	private static $instance;

	public static function instance() {
		if ( ! self::$instance ) {
			self::$instance = new self();
		}
		return self::$instance;
	}

	public function boot() {
		add_action( 'admin_menu', array( $this, 'menu' ) );
		add_action( 'admin_post_peaje402_connect', array( $this, 'connect' ) );
		add_action( 'admin_post_peaje402_save', array( $this, 'save' ) );
		add_action( 'admin_post_peaje402_credentials', array( $this, 'credentials' ) );
		add_action( 'admin_post_peaje402_disconnect', array( $this, 'disconnect' ) );
		add_action( 'admin_post_peaje402_diagnose', array( $this, 'diagnose' ) );
		add_action( 'admin_post_peaje402_prices', array( $this, 'save_prices' ) );
		add_action( 'admin_post_peaje402_reconcile', array( $this, 'reconcile' ) );
		foreach ( Peaje402_Plugin::post_types() as $type ) {
			add_filter( 'bulk_actions-edit-' . $type, array( $this, 'bulk_actions' ) );
			add_filter( 'handle_bulk_actions-edit-' . $type, array( $this, 'handle_bulk' ), 10, 3 );
			add_filter( 'manage_' . $type . '_posts_columns', array( $this, 'price_column' ) );
			add_action( 'manage_' . $type . '_posts_custom_column', array( $this, 'price_column_value' ), 10, 2 );
		}
		add_action( 'admin_notices', array( $this, 'bulk_notice' ) );
		add_action( 'add_meta_boxes', array( $this, 'meta_box' ) );
		add_action( 'save_post', array( $this, 'save_meta' ), 10, 2 );
		add_action( 'admin_enqueue_scripts', array( $this, 'assets' ) );
		add_filter( 'plugin_action_links_' . plugin_basename( PEAJE402_FILE ), array( $this, 'action_links' ) );
	}

	public function menu() {
		add_menu_page( 'Peaje 402', 'Peaje 402', 'manage_options', 'peaje402', array( $this, 'dashboard_page' ), 'dashicons-money-alt', 58 );
		add_submenu_page( 'peaje402', 'Panel', 'Panel', 'manage_options', 'peaje402', array( $this, 'dashboard_page' ) );
		add_submenu_page( 'peaje402', 'Configuración', 'Configuración', 'manage_options', 'peaje402-settings', array( $this, 'settings_page' ) );
	}

	public function assets( $hook ) {
		if ( false !== strpos( (string) $hook, 'peaje402' ) ) {
			wp_enqueue_style( 'peaje402-admin', PEAJE402_URL . 'assets/admin.css', array(), PEAJE402_VERSION );
		}
	}

	public function action_links( $links ) {
		array_unshift( $links, '<a href="' . esc_url( admin_url( 'admin.php?page=peaje402-settings' ) ) . '">Configurar</a>' );
		return $links;
	}

	private function guard( $action ) {
		if ( ! current_user_can( 'manage_options' ) ) {
			wp_die( 'Sin permiso.', 403 );
		}
		check_admin_referer( $action );
	}

	private function back( $page, $notice, $type = 'success' ) {
		set_transient( 'peaje402_notice_' . get_current_user_id(), array( 'text' => $notice, 'type' => $type ), 60 );
		wp_safe_redirect( admin_url( 'admin.php?page=' . $page ) );
		exit;
	}

	private function notice() {
		$n = get_transient( 'peaje402_notice_' . get_current_user_id() );
		if ( $n ) {
			delete_transient( 'peaje402_notice_' . get_current_user_id() );
			printf( '<div class="notice notice-%s is-dismissible"><p>%s</p></div>', esc_attr( $n['type'] ), esc_html( $n['text'] ) );
		}
	}

	private static function post_text( $name ) {
		// phpcs:ignore WordPress.Security.NonceVerification -- guard() ya revisó el nonce.
		return isset( $_POST[ $name ] ) ? trim( sanitize_text_field( wp_unslash( $_POST[ $name ] ) ) ) : '';
	}

	private static function is_allowed_backend_url( $url ) {
		if ( ! $url ) {
			return false;
		}
		if ( 0 === strpos( $url, 'https://' ) ) {
			return true;
		}
		$host      = (string) wp_parse_url( $url, PHP_URL_HOST );
		$local_env = ( function_exists( 'wp_get_environment_type' ) && 'local' === wp_get_environment_type() )
			|| ( defined( 'PEAJE402_ALLOW_LOCAL_HTTP' ) && PEAJE402_ALLOW_LOCAL_HTTP );
		if ( ! $local_env || 0 !== strpos( $url, 'http://' ) ) {
			return false; // En producción solo HTTPS.
		}
		return in_array( $host, array( 'localhost', '127.0.0.1', '::1' ), true ) || false === strpos( $host, '.' );
	}

	private static function read_general( array $s ) {
		$price = Peaje402_Money::to_cents( str_replace( '$', '', self::post_text( 'price' ) ) );
		$topup = Peaje402_Money::to_cents( str_replace( '$', '', self::post_text( 'topup' ) ) );
		if ( null !== $price && $price <= 100000 ) {
			$s['price_cents'] = $price;
		}
		if ( null !== $topup && $topup >= 500 && $topup <= 50000 ) {
			$s['topup_cents'] = $topup;
		}
		$mode                = self::post_text( 'mode' );
		$s['mode']           = in_array( $mode, array( 'bots', 'all' ), true ) ? $mode : 'bots';
		$cut                 = absint( self::post_text( 'cut_paragraphs' ) );
		$s['cut_paragraphs'] = $cut ? min( 10, $cut ) : 2;
		$pub                 = esc_url_raw( self::post_text( 'public_api_url' ) );
		if ( '' === $pub || self::is_allowed_backend_url( $pub ) ) {
			$s['public_api_url'] = rtrim( $pub, '/' );
		}
		// phpcs:disable WordPress.Security.NonceVerification
		if ( isset( $_POST['agents'] ) ) {
			$s['agents'] = implode( "\n", Peaje402_Detector::parse_list( sanitize_textarea_field( wp_unslash( $_POST['agents'] ) ) ) );
		}
		if ( isset( $_POST['free'] ) ) {
			$s['free'] = implode( "\n", Peaje402_Detector::parse_list( sanitize_textarea_field( wp_unslash( $_POST['free'] ) ) ) );
		}
		// phpcs:enable
		return $s;
	}

	// ------------------------------------------------------------- acciones

	public function connect() {
		$this->guard( 'peaje402_connect' );
		$s       = self::read_general( Peaje402_Plugin::settings() );
		$api_url = rtrim( esc_url_raw( self::post_text( 'api_url' ) ), '/' );
		$pey_key = self::post_text( 'pey_api_key' );
		if ( ! self::is_allowed_backend_url( $api_url ) ) {
			$this->back( 'peaje402-settings', 'La URL del backend debe empezar con https:// (o ser local aislada en desarrollo).', 'error' );
		}
		if ( '' === $pey_key ) {
			$this->back( 'peaje402-settings', 'Falta la llave de pey.', 'error' );
		}
		$backend = new Peaje402_Backend( $api_url, '', '', new Peaje402_WP_Transport() );
		$res     = $backend->register( array(
			'name'            => wp_specialchars_decode( get_bloginfo( 'name' ), ENT_QUOTES ),
			'url'             => home_url( '/' ),
			'pey_api_key'     => $pey_key,
			'webhook_secret'  => self::post_text( 'webhook_secret' ),
			'bank_account_id' => self::post_text( 'bank_account_id' ),
		), self::post_text( 'registration_token' ) );
		if ( 201 !== $res['status'] || empty( $res['data']['site_id'] ) ) {
			$msg = isset( $res['data']['message'] ) ? $res['data']['message'] : 'El backend no respondió.';
			$this->back( 'peaje402-settings', 'No se pudo conectar: ' . $msg, 'error' );
		}
		$s['api_url']            = $api_url;
		$s['site_id']            = $res['data']['site_id'];
		$s['webhook_url']        = $res['data']['webhook_url'];
		$s['webhook_configured'] = ! empty( $res['data']['webhook_configured'] );
		update_option( Peaje402_Plugin::OPTION, $s, false );
		update_option( Peaje402_Plugin::SECRET_OPTION, $res['data']['site_secret'], false );
		$this->back( 'peaje402-settings', 'Listo: tu sitio quedó conectado. Ya puedes cobrar a agentes de IA compatibles.' );
	}

	public function save() {
		$this->guard( 'peaje402_save' );
		update_option( Peaje402_Plugin::OPTION, self::read_general( Peaje402_Plugin::settings() ), false );
		$this->back( 'peaje402-settings', 'Cambios guardados.' );
	}

	public function credentials() {
		$this->guard( 'peaje402_credentials' );
		$fields = array();
		foreach ( array( 'pey_api_key', 'webhook_secret', 'bank_account_id' ) as $f ) {
			$v = self::post_text( $f );
			if ( '' !== $v ) {
				$fields[ $f ] = $v;
			}
		}
		if ( ! $fields ) {
			$this->back( 'peaje402-settings', 'No cambiaste nada.', 'warning' );
		}
		$res = Peaje402_Plugin::backend()->update_site( $fields );
		if ( 200 !== $res['status'] ) {
			$this->back( 'peaje402-settings', 'No se pudo actualizar en el backend.', 'error' );
		}
		$s                       = Peaje402_Plugin::settings();
		$s['webhook_configured'] = ! empty( $res['data']['webhook_configured'] );
		update_option( Peaje402_Plugin::OPTION, $s, false );
		$this->back( 'peaje402-settings', 'Credenciales de pey actualizadas.' );
	}

	public function diagnose() {
		$this->guard( 'peaje402_diagnose' );
		$s       = Peaje402_Plugin::settings();
		$backend = Peaje402_Plugin::backend( $s );
		$health  = $backend->health();
		if ( 200 !== $health['status'] ) {
			$this->back( 'peaje402-settings', 'Diagnóstico fallido: el backend no respondió (' . (int) $health['status'] . ').', 'error' );
		}
		$diag = $backend->diagnostics();
		if ( 200 !== $diag['status'] ) {
			$this->back( 'peaje402-settings', 'Backend alcanzable, pero falló la firma o conexión del sitio (' . (int) $diag['status'] . ').', 'error' );
		}
		$env_txt = ! empty( $diag['data']['simulation'] ) ? 'Simulación · sin movimiento de dinero' : 'Producción';
		$this->back( 'peaje402-settings', 'Conexión verificada correctamente (' . $env_txt . ', sitio ' . $s['site_id'] . ').' );
	}

	public function disconnect() {
		$this->guard( 'peaje402_disconnect' );
		$s            = Peaje402_Plugin::settings();
		$s['site_id'] = '';
		update_option( Peaje402_Plugin::OPTION, $s, false );
		delete_option( Peaje402_Plugin::SECRET_OPTION );
		$this->back( 'peaje402-settings', 'Sitio desconectado. Los artículos ya no se cobran.', 'warning' );
	}

	public function save_prices() {
		$this->guard( 'peaje402_prices' );
		// phpcs:ignore WordPress.Security.NonceVerification
		$prices = isset( $_POST['prices'] ) && is_array( $_POST['prices'] ) ? wp_unslash( $_POST['prices'] ) : array();
		foreach ( $prices as $post_id => $value ) {
			$post_id = absint( $post_id );
			if ( $post_id && current_user_can( 'edit_post', $post_id ) ) {
				update_post_meta( $post_id, Peaje402_Plugin::PRICE_META, Peaje402_Plugin::sanitize_price( sanitize_text_field( $value ) ) );
			}
		}
		$this->back( 'peaje402', 'Precios guardados.' );
	}

	public function reconcile() {
		$this->guard( 'peaje402_reconcile' );
		$req = self::post_text( 'request_id' );
		$tx  = self::post_text( 'transaction_id' );
		if ( '' !== $tx && ! preg_match( '/^[A-Za-z0-9_-]{6,40}$/', $tx ) ) {
			$this->back( 'peaje402', 'El transactionId de pey no tiene un formato válido.', 'error' );
		}
		$res = Peaje402_Plugin::backend()->reconcile( $req, $tx );
		if ( 200 !== $res['status'] ) {
			$msg = isset( $res['data']['message'] ) ? (string) $res['data']['message'] : 'el backend no respondió';
			$this->back( 'peaje402', 'No se pudo conciliar: ' . $msg . '. Nada se abonó.', 'error' );
		}
		$st = isset( $res['data']['status'] ) ? (string) $res['data']['status'] : '';
		if ( 'PAID' === $st ) {
			$this->back( 'peaje402', 'pey confirmó el pago y se abonó al bolsillo del agente.' );
		}
		$this->back( 'peaje402', 'pey aún no confirma ese pago (estado ' . $st . '). Nada se abonó; sigue en revisión.', 'warning' );
	}

	// ------------------------------------------------------------- lista de entradas

	public function bulk_actions( $actions ) {
		$actions['peaje402_default'] = 'Peaje 402: cobrar con precio general';
		$actions['peaje402_free']    = 'Peaje 402: dejar gratis para agentes';
		return $actions;
	}

	public function handle_bulk( $redirect, $action, $ids ) {
		if ( ! in_array( $action, array( 'peaje402_default', 'peaje402_free' ), true ) ) {
			return $redirect;
		}
		$done = 0;
		foreach ( (array) $ids as $id ) {
			$id = absint( $id );
			if ( $id && current_user_can( 'edit_post', $id ) ) {
				update_post_meta( $id, Peaje402_Plugin::PRICE_META, 'peaje402_free' === $action ? '0' : '' );
				++$done;
			}
		}
		return add_query_arg( 'peaje402_bulk', $done, $redirect );
	}

	public function bulk_notice() {
		// phpcs:ignore WordPress.Security.NonceVerification -- solo muestra un conteo.
		if ( isset( $_GET['peaje402_bulk'] ) ) {
			printf( '<div class="notice notice-success is-dismissible"><p>Peaje 402: %d entradas actualizadas.</p></div>', absint( $_GET['peaje402_bulk'] ) );
		}
	}

	public function price_column( $cols ) {
		$cols['peaje402'] = 'Peaje 402';
		return $cols;
	}

	public function price_column_value( $col, $post_id ) {
		if ( 'peaje402' !== $col ) {
			return;
		}
		$meta  = get_post_meta( $post_id, Peaje402_Plugin::PRICE_META, true );
		$price = Peaje402_Plugin::price_for( $post_id );
		if ( $price <= 0 ) {
			echo 'Gratis';
		} else {
			echo esc_html( '$' . Peaje402_Money::fmt( $price ) . ( '' === $meta ? ' (general)' : ' (propio)' ) );
		}
	}

	// ------------------------------------------------------------- páginas

	public function settings_page() {
		$s         = Peaje402_Plugin::settings();
		$connected = Peaje402_Plugin::backend( $s )->is_connected();
		echo '<div class="wrap peaje402-admin"><h1>Peaje 402</h1>';
		$this->notice();
		if ( ! $connected ) {
			$this->wizard( $s );
		} else {
			$this->connected( $s );
		}
		echo '</div>';
	}

	private function general_fields( array $s ) {
		?>
		<table class="form-table" role="presentation">
			<tr><th><label for="p402-price">Precio por artículo</label></th>
				<td>$ <input id="p402-price" name="price" type="text" class="small-text" value="<?php echo esc_attr( Peaje402_Money::fmt( $s['price_cents'] ) ); ?>"> MXN
				<p class="description">Se aplica a todas las entradas. Puedes cambiarlo en cada artículo; 0 lo deja gratis.</p></td></tr>
			<tr><th>Quién paga</th>
				<td><label><input type="radio" name="mode" value="bots" <?php checked( $s['mode'], 'bots' ); ?>> Solo agentes de IA compatibles <em>(recomendado: las personas leen gratis)</em></label><br>
				<label><input type="radio" name="mode" value="all" <?php checked( $s['mode'], 'all' ); ?>> Agentes y personas <em>(las personas ven "Lee completo por $5")</em></label></td></tr>
			<tr><th><label for="p402-topup">Recarga sugerida</label></th>
				<td>$ <input id="p402-topup" name="topup" type="text" class="small-text" value="<?php echo esc_attr( Peaje402_Money::fmt( $s['topup_cents'] ) ); ?>"> MXN
				<p class="description">Lo que se sugiere cargar al bolsillo por sitio con cada push CoDi. Entre $5 y $500.</p></td></tr>
		</table>
		<?php
	}

	private function wizard( array $s ) {
		?>
		<p class="peaje402-lead">Cobra en pesos a agentes de IA compatibles que leen tu blog. Las personas siguen leyendo gratis. El dinero llega a tu CLABE con CoDi, vía pey.</p>
		<form method="post" action="<?php echo esc_url( admin_url( 'admin-post.php' ) ); ?>" class="peaje402-wizard">
			<input type="hidden" name="action" value="peaje402_connect">
			<?php wp_nonce_field( 'peaje402_connect' ); ?>
			<section class="peaje402-step"><h2><span>1</span> Tu cuenta de pey</h2>
				<table class="form-table" role="presentation">
					<tr><th><label for="p402-key">Llave de API de pey</label></th>
						<td><input id="p402-key" name="pey_api_key" type="password" class="regular-text" autocomplete="off" required>
						<p class="description">Se cifra con KMS en el backend. WordPress no la almacena.</p></td></tr>
					<tr><th><label for="p402-whsec">Secreto de webhook</label> <em>(opcional)</em></th>
						<td><input id="p402-whsec" name="webhook_secret" type="password" class="regular-text" autocomplete="off" placeholder="whsec_...">
						<p class="description">Recomendado para acreditación inmediata; sin él, el backend usa consulta de respaldo.</p></td></tr>
					<tr><th><label for="p402-bank">bankAccountId</label> <em>(opcional)</em></th>
						<td><input id="p402-bank" name="bank_account_id" type="text" class="regular-text">
						<p class="description">Solo si tienes varias CLABE en pey.</p></td></tr>
				</table></section>
			<section class="peaje402-step"><h2><span>2</span> Precio y modo</h2><?php $this->general_fields( $s ); ?></section>
			<section class="peaje402-step"><h2><span>3</span> Conectar</h2>
				<table class="form-table" role="presentation">
					<tr><th><label for="p402-api">Backend de Peaje 402</label></th>
						<td><input id="p402-api" name="api_url" type="url" class="regular-text" value="<?php echo esc_attr( $s['api_url'] ); ?>" required placeholder="https://xxxx.execute-api.us-east-2.amazonaws.com"></td></tr>
					<tr><th><label for="p402-pub-api">URL pública del backend</label> <em>(opcional)</em></th>
						<td><input id="p402-pub-api" name="public_api_url" type="url" class="regular-text" value="<?php echo esc_attr( $s['public_api_url'] ); ?>" placeholder="Igual al backend salvo en contenedores locales"></td></tr>
					<tr><th><label for="p402-token">Token de registro</label></th>
						<td><input id="p402-token" name="registration_token" type="password" class="regular-text" autocomplete="off">
						<p class="description">Requerido en producción; el registro público está cerrado por defecto.</p></td></tr>
				</table>
				<?php submit_button( 'Conectar mi sitio', 'primary large' ); ?></section>
		</form>
		<?php
	}

	private function render_diagnostics_box( array $s ) {
		$backend = Peaje402_Plugin::backend( $s );
		$health  = $backend->health();
		$diag    = $backend->diagnostics();
		$ok      = ( 200 === $health['status'] && 200 === $diag['status'] );
		$data    = $ok ? $diag['data'] : array();
		$env_str = ! empty( $data['simulation'] ) ? 'Simulación · sin movimiento de dinero' : ( $ok ? 'Producción' : 'Sin respuesta' );
		$last    = ! empty( $data['last_payment'] ) ? $data['last_payment'] : null;
		?>
		<div class="peaje402-card <?php echo $ok ? 'peaje402-ok' : 'peaje402-warn'; ?>">
			<h2>Diagnóstico de conexión</h2>
			<table class="widefat striped">
				<tbody>
					<tr><th>Estado del backend</th><td><?php echo $ok ? 'Conectado (HTTP 200)' : 'Error de conexión (HTTP ' . (int) $health['status'] . ' / ' . (int) $diag['status'] . ')'; ?></td></tr>
					<tr><th>Entorno</th><td><strong><?php echo esc_html( $env_str ); ?></strong></td></tr>
					<tr><th>Sitio</th><td><code><?php echo esc_html( $s['site_id'] ); ?></code></td></tr>
					<tr><th>Webhook configurado</th><td><?php echo ! empty( $data['webhook_configured'] ) ? 'Sí (' . esc_html( $s['webhook_url'] ) . ')' : 'No (usando consulta de respaldo)'; ?></td></tr>
					<tr><th>Última confirmación de pago</th><td>
						<?php
						if ( $last ) {
							echo esc_html( wp_date( 'j M Y H:i', (int) $last['at'] ) . ' · ref ' . $last['ref'] . ' (' . $last['source'] . ')' );
						} else {
							echo 'Aún sin pagos confirmados.';
						}
						?>
					</td></tr>
				</tbody>
			</table>
			<form method="post" action="<?php echo esc_url( admin_url( 'admin-post.php' ) ); ?>" style="margin-top:12px;">
				<input type="hidden" name="action" value="peaje402_diagnose"><?php wp_nonce_field( 'peaje402_diagnose' ); ?>
				<?php submit_button( 'Probar conexión', 'secondary', 'submit', false ); ?>
			</form>
		</div>
		<?php
	}


	/** Cuenta artículos publicados que hoy cobran a agentes (precio > 0). */
	private static function monetized_count() {
		$ids   = get_posts( array( 'numberposts' => 200, 'post_type' => Peaje402_Plugin::post_types(), 'post_status' => 'publish', 'fields' => 'ids' ) );
		$count = 0;
		foreach ( $ids as $id ) {
			if ( Peaje402_Plugin::price_for( $id ) > 0 ) {
				++$count;
			}
		}
		return array( $count, count( $ids ) );
	}

	private static function request_status_label( $status ) {
		$map = array(
			'INITIATING'        => array( 'Enviando push', 'pending' ),
			'PENDING'           => array( 'Esperando aprobación en el banco', 'pending' ),
			'AMBIGUOUS'         => array( 'Respuesta incierta de pey (en revisión, sin segundo push)', 'pending' ),
			'ABANDONED'         => array( 'El agente dejó de esperar (un pago tardío se abona)', 'pending' ),
			'PAID'              => array( 'Pagado y abonado', 'ok' ),
			'PAID_HELD'         => array( 'Pagado y retenido por saldo máximo', 'pending' ),
			'EXPIRED'           => array( 'Vencido sin pago', 'muted' ),
			'AMBIGUOUS_EXPIRED' => array( 'Vencido en revisión', 'pending' ),
			'REJECTED'          => array( 'Rechazado por el banco', 'muted' ),
			'FAILED'            => array( 'No se pudo enviar el push', 'muted' ),
			'AMOUNT_MISMATCH'   => array( 'Importe distinto (en revisión)', 'pending' ),
		);
		return isset( $map[ $status ] ) ? $map[ $status ] : array( $status, 'muted' );
	}

	/** Lista de puesta en marcha: distingue "configurado" de "verificado". */
	private function render_setup_status( array $s, $diag_res = null ) {
		$backend  = Peaje402_Plugin::backend( $s );
		$health   = $backend->health();
		$diag     = $diag_res ? $diag_res : $backend->diagnostics();
		$reach    = 200 === $health['status'];
		$signed   = 200 === $diag['status'];
		$d        = $signed ? $diag['data'] : array();
		$sim      = ! empty( $d['simulation'] );
		list( $monetized, $published ) = self::monetized_count();
		$rows = array();
		$rows[] = array( 'Backend conectado', $reach && $signed ? 'ok' : 'bad',
			$reach && $signed ? 'Responde y acepta la firma de este sitio' : ( $reach ? 'Responde, pero rechazó la firma del sitio' : 'Sin respuesta (HTTP ' . (int) $health['status'] . ')' ) );
		$rows[] = array( 'Cuenta de pey configurada', $signed ? 'ok' : 'bad',
			$signed ? 'Llave guardada cifrada en el backend' . ( ! empty( $d['bank_account_configured'] ) ? ' · cuenta bancaria elegida' : '' ) : 'Sin confirmar' );
		$rows[] = array( 'Webhook configurado', ! empty( $d['webhook_configured'] ) ? 'ok' : 'pending',
			! empty( $d['webhook_configured'] ) ? 'Secreto whsec_ guardado · URL ' . $s['webhook_url'] : 'Sin secreto: se acredita por consulta a pey' );
		$verified_at = isset( $d['last_webhook_verified_at'] ) ? $d['last_webhook_verified_at'] : null;
		$rows[] = array( 'Último webhook verificado', $verified_at ? 'ok' : 'pending',
			$verified_at ? 'Firma válida recibida el ' . wp_date( 'j M Y H:i', (int) $verified_at ) : 'Aún no llega un webhook con firma válida (configurado ≠ verificado)' );
		$rows[] = array( 'Modo', $sim ? 'pending' : 'ok', $sim ? 'Simulación · sin movimiento de dinero' : ( $signed ? 'Producción · cobros CoDi reales' : '—' ) );
		$last = isset( $d['last_request'] ) ? $d['last_request'] : null;
		if ( $last ) {
			list( $label, $tone ) = self::request_status_label( (string) $last['status'] );
			$rows[] = array( 'Última recarga', $tone, $label . ' · ' . wp_date( 'j M H:i', (int) $last['at'] ) );
		} else {
			$rows[] = array( 'Última recarga', 'muted', 'Aún no hay recargas' );
		}
		$rows[] = array( 'Artículos monetizados', $monetized ? 'ok' : 'pending', sprintf( '%d de %d publicados cobran a agentes', $monetized, $published ) );
		if ( ! empty( $d['review_count'] ) ) {
			$rows[] = array( 'Pagos en revisión', 'pending', sprintf( '%d por conciliar en el Panel', (int) $d['review_count'] ) );
		}
		$icons = array( 'ok' => '✓', 'bad' => '✕', 'pending' => '•', 'muted' => '–' );
		?>
		<div class="peaje402-card peaje402-status">
			<h2>Puesta en marcha</h2>
			<ul>
			<?php foreach ( $rows as $r ) : ?>
				<li class="peaje402-st-<?php echo esc_attr( $r[1] ); ?>"><span aria-hidden="true"><?php echo esc_html( $icons[ $r[1] ] ); ?></span>
					<strong><?php echo esc_html( $r[0] ); ?></strong> <em><?php echo esc_html( $r[2] ); ?></em></li>
			<?php endforeach; ?>
			</ul>
		</div>
		<?php
	}

	private function connected( array $s ) {
		$url = admin_url( 'admin-post.php' );
		$this->render_setup_status( $s );
		$this->render_diagnostics_box( $s );
		?>
		<div class="peaje402-card">
			<p>Pruébalo como agente compatible: <code>curl -i -H "Accept: text/markdown" <?php echo esc_html( $this->sample_url() ); ?></code></p>
			<p class="description">Nota sobre caché: Peaje 402 envía <code>Vary: User-Agent, Accept, Authorization</code> y <code>Cache-Control: no-store</code> en respuestas 402/pagadas. Si usas caché de página completa, excluye cabeceras <code>Accept: text/markdown</code> y <code>Authorization</code>.</p>
		</div>
		<form method="post" action="<?php echo esc_url( $url ); ?>">
			<input type="hidden" name="action" value="peaje402_save"><?php wp_nonce_field( 'peaje402_save' ); ?>
			<h2>Cobro</h2><?php $this->general_fields( $s ); ?>
			<h2>Detección de agentes y rutas</h2>
			<table class="form-table" role="presentation">
				<tr><th><label for="p402-pub-api2">URL pública del backend</label></th>
					<td><input id="p402-pub-api2" name="public_api_url" type="url" class="regular-text" value="<?php echo esc_attr( $s['public_api_url'] ); ?>" placeholder="<?php echo esc_attr( $s['api_url'] ); ?>">
					<p class="description">Dirección anunciada en <code>PAYMENT-REQUIRED</code> para clientes externos. Déjala vacía si coincide con el backend.</p></td></tr>
				<tr><th><label for="p402-agents">Agentes que pagan</label></th>
					<td><textarea id="p402-agents" name="agents" rows="6" class="large-text code"><?php echo esc_textarea( $s['agents'] ); ?></textarea>
					<p class="description">Uno por línea, se busca en el user agent. También pagan quienes piden <code>Accept: application/json</code> o <code>text/markdown</code>.</p></td></tr>
				<tr><th><label for="p402-free">Pasan gratis</label></th>
					<td><textarea id="p402-free" name="free" rows="4" class="large-text code"><?php echo esc_textarea( $s['free'] ); ?></textarea>
					<p class="description">Buscadores, para no afectar SEO.</p></td></tr>
				<tr><th><label for="p402-cut">Párrafos gratis para personas</label></th>
					<td><input id="p402-cut" name="cut_paragraphs" type="number" min="1" max="10" class="small-text" value="<?php echo esc_attr( $s['cut_paragraphs'] ); ?>">
					<p class="description">Solo aplica si activas cobro a personas.</p></td></tr>
			</table>
			<?php submit_button( 'Guardar cambios' ); ?>
		</form>
		<form method="post" action="<?php echo esc_url( $url ); ?>">
			<input type="hidden" name="action" value="peaje402_credentials"><?php wp_nonce_field( 'peaje402_credentials' ); ?>
			<h2>Credenciales de pey</h2>
			<table class="form-table" role="presentation">
				<tr><th><label for="p402-key2">Nueva llave de pey</label></th><td><input id="p402-key2" name="pey_api_key" type="password" class="regular-text" autocomplete="off"></td></tr>
				<tr><th><label for="p402-wh2">Secreto de webhook</label></th><td><input id="p402-wh2" name="webhook_secret" type="password" class="regular-text" autocomplete="off" placeholder="whsec_..."></td></tr>
				<tr><th><label for="p402-bank2">bankAccountId</label></th><td><input id="p402-bank2" name="bank_account_id" type="text" class="regular-text"></td></tr>
			</table>
			<?php submit_button( 'Actualizar en el backend', 'secondary' ); ?>
		</form>
		<form method="post" action="<?php echo esc_url( $url ); ?>" onsubmit="return confirm('¿Desconectar? Los artículos dejarán de cobrarse.');">
			<input type="hidden" name="action" value="peaje402_disconnect"><?php wp_nonce_field( 'peaje402_disconnect' ); ?>
			<?php submit_button( 'Desconectar este sitio', 'delete' ); ?>
		</form>
		<?php
	}

	private function sample_url() {
		$posts = get_posts( array( 'numberposts' => 1, 'post_type' => 'post', 'post_status' => 'publish' ) );
		return $posts ? get_permalink( $posts[0] ) : home_url( '/' );
	}

	private static function delta( $cur, $prev ) {
		$c = (float) $cur;
		$p = (float) $prev;
		if ( $p <= 0 ) {
			return $c > 0 ? 'nuevo' : 'sin cambio';
		}
		$pct = round( ( $c - $p ) / $p * 100 );
		return ( $pct >= 0 ? '+' : '' ) . $pct . '%';
	}

	public function dashboard_page() {
		$s = Peaje402_Plugin::settings();
		echo '<div class="wrap peaje402-admin"><h1>Peaje 402 · Panel del editor</h1>';
		$this->notice();
		$backend = Peaje402_Plugin::backend( $s );
		if ( ! $backend->is_connected() ) {
			echo '<p>Primero conecta tu sitio en <a href="' . esc_url( admin_url( 'admin.php?page=peaje402-settings' ) ) . '">Configuración</a>. Son tres pasos.</p></div>';
			return;
		}
		$res = $backend->stats();
		if ( 200 !== $res['status'] ) {
			echo '<div class="notice notice-error"><p>No pudimos leer tus números del backend (HTTP ' . (int) $res['status'] . ').</p></div>';
			echo '</div>';
			return;
		}
		$d = $res['data'];
		$g = function ( $path, $default = '0.00' ) use ( $d ) {
			$cur = $d;
			foreach ( explode( '.', $path ) as $k ) {
				if ( ! is_array( $cur ) || ! array_key_exists( $k, $cur ) ) {
					return $default;
				}
				$cur = $cur[ $k ];
			}
			return $cur;
		};
		if ( ! empty( $d['simulation'] ) ) {
			echo '<div class="notice notice-warning peaje402-sim"><p><strong>' . esc_html( $d['simulation_label'] ) . '</strong> · todos los números de este panel vienen del simulador local.</p></div>';
		}
		$held_n = (int) $g( 'held.count', 0 );
		$review = (int) $g( 'review_count', 0 );
		?>
		<div class="peaje402-cards">
			<div class="peaje402-card peaje402-money"><span>Dinero CoDi recibido</span><strong>$<?php echo esc_html( $g( 'codi_received' ) ); ?></strong>
				<em><?php echo esc_html( (int) $g( 'topups.count', 0 ) ); ?> recargas confirmadas por pey<?php echo $held_n ? esc_html( ' · ' . $held_n . ' retenida(s)' ) : ''; ?></em></div>
			<div class="peaje402-card"><span>Saldo disponible de agentes</span><strong>$<?php echo esc_html( $g( 'pending_balance' ) ); ?></strong>
				<em>Prepagado, aún sin consumir en tu sitio</em></div>
			<div class="peaje402-card"><span>Consumido</span><strong>$<?php echo esc_html( $g( 'consumed' ) ); ?></strong>
				<em><?php echo esc_html( (int) $g( 'agents.charges', 0 ) ); ?> lecturas de agentes · <?php echo esc_html( (int) $g( 'agents.rereads', 0 ) ); ?> relecturas gratis</em></div>
			<div class="peaje402-card <?php echo ( $review || $held_n ) ? 'peaje402-attn' : ''; ?>"><span>Pendiente de conciliación</span><strong><?php echo esc_html( $review ); ?></strong>
				<em><?php echo $review ? 'Revisa la tabla de abajo' : 'Nada por revisar'; ?><?php echo $held_n ? esc_html( ' · $' . $g( 'held.total' ) . ' retenido a favor de agentes' ) : ''; ?></em></div>
		</div>
		<p class="description">La recarga CoDi es el dinero que llega a tu CLABE. Cada lectura descuenta de ese saldo prepagado; por eso «recibido» y «consumido» nunca se suman como dos ingresos.</p>

		<?php $cur = $g( 'periods.current', array() ); $prev = $g( 'periods.previous', array() ); ?>
		<?php if ( $cur ) : ?>
		<h2>Últimos <?php echo esc_html( (int) $g( 'periods.days', 7 ) ); ?> días contra los anteriores</h2>
		<table class="widefat striped peaje402-compare"><thead><tr><th></th><th>Ahora</th><th>Antes</th><th>Cambio</th></tr></thead><tbody>
			<tr><th>Dinero CoDi recibido</th><td>$<?php echo esc_html( $cur['codi_received'] ); ?></td><td>$<?php echo esc_html( $prev['codi_received'] ); ?></td><td><?php echo esc_html( self::delta( $cur['codi_received'], $prev['codi_received'] ) ); ?></td></tr>
			<tr><th>Consumido</th><td>$<?php echo esc_html( $cur['consumed'] ); ?></td><td>$<?php echo esc_html( $prev['consumed'] ); ?></td><td><?php echo esc_html( self::delta( $cur['consumed'], $prev['consumed'] ) ); ?></td></tr>
			<tr><th>Lecturas de agentes</th><td><?php echo esc_html( $cur['charges'] ); ?></td><td><?php echo esc_html( $prev['charges'] ); ?></td><td><?php echo esc_html( self::delta( $cur['charges'], $prev['charges'] ) ); ?></td></tr>
			<tr><th>Relecturas gratis</th><td><?php echo esc_html( $cur['rereads'] ); ?></td><td><?php echo esc_html( $prev['rereads'] ); ?></td><td><?php echo esc_html( self::delta( $cur['rereads'], $prev['rereads'] ) ); ?></td></tr>
		</tbody></table>
		<?php endif; ?>

		<h2>Artículos que más leen los agentes</h2>
		<table class="widefat striped"><thead><tr><th>Artículo</th><th>Consumo</th><th>Lecturas</th><th>Relecturas gratis</th></tr></thead><tbody>
		<?php $top = (array) $g( 'top_articles', array() ); ?>
		<?php if ( ! $top ) : ?><tr><td colspan="4">Aún no hay lecturas de agentes.</td></tr><?php endif; ?>
		<?php foreach ( $top as $t ) : ?>
			<?php $pid = absint( $t['post_id'] ); $title = $t['title'] ? $t['title'] : ( $pid ? get_the_title( $pid ) : 'Artículo ' . $t['post_id'] ); ?>
			<tr><td><?php echo $pid && current_user_can( 'edit_post', $pid ) ? '<a href="' . esc_url( get_edit_post_link( $pid ) ) . '">' . esc_html( $title ) . '</a>' : esc_html( $title ); ?></td>
				<td>$<?php echo esc_html( $t['total'] ); ?></td><td><?php echo esc_html( $t['charges'] ); ?></td><td><?php echo esc_html( $t['rereads'] ); ?></td></tr>
		<?php endforeach; ?>
		</tbody></table>

		<?php $this->render_review_queue( $backend ); ?>

		<h2>Últimos movimientos</h2>
		<table class="widefat striped"><thead><tr><th>Cuándo</th><th>Movimiento</th><th>Quién</th><th>Monto</th><th>Referencia</th></tr></thead><tbody>
		<?php if ( empty( $d['recent'] ) ) : ?>
			<tr><td colspan="5">Aún no hay movimientos.</td></tr>
		<?php endif; ?>
		<?php foreach ( (array) $g( 'recent', array() ) as $m ) : ?>
			<?php
			$what = $m['title'] ? $m['title'] : 'Artículo ' . $m['post_id'];
			if ( 'topup' === $m['type'] ) {
				$label = 'Recarga CoDi recibida' . ( ! empty( $m['late'] ) ? ' (conciliación tardía)' : '' );
			} elseif ( 'held' === $m['type'] ) {
				$label = 'Recarga CoDi recibida y retenida (no cabía en el saldo máximo)';
			} elseif ( 'reread' === $m['type'] ) {
				$label = 'Relectura gratis: ' . $what;
			} else {
				$label = 'Lectura cobrada: ' . $what;
			}
			// La identidad del agente se verifica con su pase firmado por el backend; el user agent solo es declarado.
			$who     = 'agent' === $m['kind'] ? 'Agente (identidad verificada por pase)' : 'Lector';
			$ref_txt = ! empty( $m['ref'] ) ? $m['ref'] . ( ! empty( $m['source'] ) ? ' (' . $m['source'] . ')' : '' ) : '—';
			?>
			<tr>
				<td><?php echo esc_html( wp_date( 'j M H:i', (int) $m['at'] ) ); ?></td>
				<td><?php echo esc_html( $label ); ?></td>
				<td><?php echo esc_html( $who ); ?></td>
				<td><?php echo esc_html( ( in_array( $m['type'], array( 'topup', 'held' ), true ) ? '+' : '−' ) . '$' . $m['amount'] ); ?></td>
				<td><code><?php echo esc_html( $ref_txt ); ?></code></td>
			</tr>
		<?php endforeach; ?>
		</tbody></table>
		<p class="description">«Verificada por pase»: el agente pagó con un pase de un solo sitio emitido por el backend. Quién dice ser (su user agent) es solo declarado; la detección de bots es heurística y cooperativa.</p>
		<?php
		$posts = get_posts( array( 'numberposts' => 20, 'post_type' => Peaje402_Plugin::post_types(), 'post_status' => 'publish' ) );
		?>
		<h2>Precio por artículo</h2>
		<form method="post" action="<?php echo esc_url( admin_url( 'admin-post.php' ) ); ?>">
			<input type="hidden" name="action" value="peaje402_prices"><?php wp_nonce_field( 'peaje402_prices' ); ?>
			<table class="widefat striped"><thead><tr><th>Artículo</th><th>Precio (vacío = general $<?php echo esc_html( Peaje402_Money::fmt( $s['price_cents'] ) ); ?>, 0 = gratis)</th></tr></thead><tbody>
			<?php foreach ( $posts as $p ) : ?>
				<?php if ( ! current_user_can( 'edit_post', $p->ID ) ) { continue; } ?>
				<tr><td><a href="<?php echo esc_url( get_edit_post_link( $p->ID ) ); ?>"><?php echo esc_html( get_the_title( $p ) ); ?></a></td>
					<td>$ <input type="text" class="small-text" inputmode="decimal" aria-label="<?php echo esc_attr( 'Precio de ' . get_the_title( $p ) ); ?>" name="prices[<?php echo esc_attr( $p->ID ); ?>]" value="<?php echo esc_attr( get_post_meta( $p->ID, Peaje402_Plugin::PRICE_META, true ) ); ?>"></td></tr>
			<?php endforeach; ?>
			</tbody></table>
			<?php submit_button( 'Guardar precios' ); ?>
		</form></div>
		<?php
	}

	private function render_review_queue( Peaje402_Backend $backend ) {
		$res   = $backend->review();
		$items = ( 200 === $res['status'] && ! empty( $res['data']['items'] ) ) ? $res['data']['items'] : array();
		?>
		<h2>Pagos en revisión</h2>
		<p class="description">Aquí aparece el dinero que pudo haber llegado sin abonarse: respuestas inciertas de pey, importes distintos o pagos retenidos por el saldo máximo. Conciliar vuelve a preguntarle a pey; nada se abona sin que pey confirme el pago exacto en MXN por CoDi.</p>
		<table class="widefat striped"><thead><tr><th>Cuándo</th><th>Estado</th><th>Motivo</th><th>Monto</th><th>Referencias</th><th>Acción</th></tr></thead><tbody>
		<?php if ( ! $items ) : ?><tr><td colspan="6">Nada por revisar.</td></tr><?php endif; ?>
		<?php foreach ( $items as $it ) : ?>
			<?php list( $label ) = self::request_status_label( (string) $it['status'] ); ?>
			<tr>
				<td><?php echo esc_html( wp_date( 'j M H:i', (int) $it['at'] ) ); ?></td>
				<td><?php echo esc_html( $label ); ?></td>
				<td><code><?php echo esc_html( (string) $it['reason'] ); ?></code></td>
				<td>$<?php echo esc_html( $it['amount'] ); ?><?php echo isset( $it['observed'] ) && null !== $it['observed'] ? esc_html( ' (pey informó $' . $it['observed'] . ')' ) : ''; ?></td>
				<td><code><?php echo esc_html( $it['request_ref'] . ' · ' . ( $it['tx_ref'] ? $it['tx_ref'] : 'sin transacción' ) ); ?></code></td>
				<td>
					<?php if ( 'PAID_HELD' !== $it['status'] ) : ?>
					<form method="post" action="<?php echo esc_url( admin_url( 'admin-post.php' ) ); ?>" class="peaje402-inline">
						<input type="hidden" name="action" value="peaje402_reconcile"><?php wp_nonce_field( 'peaje402_reconcile' ); ?>
						<input type="hidden" name="request_id" value="<?php echo esc_attr( $it['request_id'] ); ?>">
						<?php if ( ! $it['tx_ref'] ) : ?>
							<input type="text" name="transaction_id" class="regular-text" placeholder="transactionId de tu tablero de pey (opcional)" aria-label="transactionId de pey">
						<?php endif; ?>
						<button class="button">Conciliar con pey</button>
					</form>
					<?php else : ?>
						Se abona solo cuando el agente tenga espacio.
					<?php endif; ?>
				</td>
			</tr>
		<?php endforeach; ?>
		</tbody></table>
		<?php
	}

	// ------------------------------------------------------------- editor

	public function meta_box() {
		foreach ( Peaje402_Plugin::post_types() as $type ) {
			add_meta_box( 'peaje402', 'Peaje 402', array( $this, 'render_meta_box' ), $type, 'side' );
		}
	}

	public function render_meta_box( $post ) {
		$s     = Peaje402_Plugin::settings();
		$meta  = (string) get_post_meta( $post->ID, Peaje402_Plugin::PRICE_META, true );
		$mode  = '' === $meta ? 'general' : ( '0' === $meta || '0.00' === $meta ? 'free' : 'custom' );
		$price = Peaje402_Plugin::price_for( $post->ID );
		wp_nonce_field( 'peaje402_meta', 'peaje402_meta_nonce' );
		?>
		<fieldset class="peaje402-meta">
			<legend class="screen-reader-text">Precio para agentes</legend>
			<label><input type="radio" name="peaje402_mode" value="general" <?php checked( $mode, 'general' ); ?>> Precio general ($<?php echo esc_html( Peaje402_Money::fmt( $s['price_cents'] ) ); ?> MXN)</label><br>
			<label><input type="radio" name="peaje402_mode" value="custom" <?php checked( $mode, 'custom' ); ?>> Precio propio:</label>
			$ <input id="peaje402-price" name="peaje402_price" type="text" inputmode="decimal" class="small-text" aria-label="Precio propio en MXN" value="<?php echo esc_attr( 'custom' === $mode ? $meta : '' ); ?>" placeholder="<?php echo esc_attr( Peaje402_Money::fmt( $s['price_cents'] ) ); ?>"><br>
			<label><input type="radio" name="peaje402_mode" value="free" <?php checked( $mode, 'free' ); ?>> Gratis para agentes</label>
		</fieldset>
		<p class="description">Las personas leen gratis cuando el modo es «Solo agentes».</p>
		<?php if ( 'publish' === $post->post_status ) : ?>
		<details class="peaje402-preview"><summary>Vista previa: persona y agente</summary>
			<p><strong>Persona:</strong> ve el artículo completo, gratis. <a href="<?php echo esc_url( get_permalink( $post ) ); ?>" target="_blank" rel="noopener">Abrir</a></p>
			<p><strong>Agente sin pase:</strong> recibe <code>HTTP 402</code> por $<?php echo esc_html( Peaje402_Money::fmt( $price ) ); ?> MXN<?php echo $price <= 0 ? ' (gratis: recibe el artículo)' : ''; ?> y solo este resumen:</p>
			<blockquote><?php echo esc_html( Peaje402_Markdown::summary( wp_strip_all_tags( $post->post_content ) ) ?: '(el artículo es corto: no se adelanta texto)' ); ?></blockquote>
			<p><strong>Agente con pase y saldo:</strong> recibe el Markdown completo y se cobra una sola vez; releer es gratis.</p>
		</details>
		<?php endif; ?>
		<?php
	}

	public function save_meta( $post_id, $post ) {
		if ( ! isset( $_POST['peaje402_meta_nonce'] ) || ! wp_verify_nonce( sanitize_key( $_POST['peaje402_meta_nonce'] ), 'peaje402_meta' )
			|| ( defined( 'DOING_AUTOSAVE' ) && DOING_AUTOSAVE ) || ! current_user_can( 'edit_post', $post_id ) ) {
			return;
		}
		$mode  = isset( $_POST['peaje402_mode'] ) ? sanitize_key( wp_unslash( $_POST['peaje402_mode'] ) ) : 'custom';
		$value = isset( $_POST['peaje402_price'] ) ? sanitize_text_field( wp_unslash( $_POST['peaje402_price'] ) ) : '';
		if ( 'general' === $mode ) {
			$value = '';
		} elseif ( 'free' === $mode ) {
			$value = '0';
		}
		update_post_meta( $post_id, Peaje402_Plugin::PRICE_META, Peaje402_Plugin::sanitize_price( $value ) );
	}
}
