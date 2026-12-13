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
		$host = (string) wp_parse_url( $url, PHP_URL_HOST );
		if ( in_array( $host, array( 'localhost', '127.0.0.1', '::1' ), true ) ) {
			return true;
		}
		$local_env = ( function_exists( 'wp_get_environment_type' ) && 'local' === wp_get_environment_type() )
			|| ( defined( 'PEAJE402_ALLOW_LOCAL_HTTP' ) && PEAJE402_ALLOW_LOCAL_HTTP );
		return $local_env && 0 === strpos( $url, 'http://' ) && false === strpos( $host, '.' );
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

	private function connected( array $s ) {
		$url = admin_url( 'admin-post.php' );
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

	public function dashboard_page() {
		$s = Peaje402_Plugin::settings();
		echo '<div class="wrap peaje402-admin"><h1>Peaje 402 · Panel del editor</h1>';
		$this->notice();
		$backend = Peaje402_Plugin::backend( $s );
		if ( ! $backend->is_connected() ) {
			echo '<p>Primero conecta tu sitio en <a href="' . esc_url( admin_url( 'admin.php?page=peaje402-settings' ) ) . '">Configuración</a>. Toma un minuto.</p></div>';
			return;
		}
		$res = $backend->stats();
		if ( 200 !== $res['status'] ) {
			echo '<div class="notice notice-error"><p>No pudimos leer tus números del backend (HTTP ' . (int) $res['status'] . ').</p></div>';
		} else {
			$d = $res['data'];
			if ( ! empty( $d['simulation'] ) ) {
				echo '<div class="notice notice-warning"><p><strong>' . esc_html( $d['simulation_label'] ) . '</strong></p></div>';
			}
			$rereads = isset( $d['agents']['rereads'] ) ? (int) $d['agents']['rereads'] : 0;
			$pending = isset( $d['pending_balance'] ) ? (string) $d['pending_balance'] : '0.00';
			?>
			<div class="peaje402-cards">
				<div class="peaje402-card">
					<span>Recargas CoDi (ingreso bancario)</span>
					<strong>$<?php echo esc_html( $d['topups']['total'] ); ?></strong>
					<em><?php echo esc_html( $d['topups']['count'] ); ?> recargas confirmadas</em>
				</div>
				<div class="peaje402-card">
					<span>Consumo de agentes</span>
					<strong>$<?php echo esc_html( $d['agents']['total'] ); ?></strong>
					<em><?php echo esc_html( $d['agents']['charges'] ); ?> lecturas cobradas · <?php echo esc_html( $rereads ); ?> relecturas gratis</em>
				</div>
				<div class="peaje402-card">
					<span>Saldo pendiente de consumo</span>
					<strong>$<?php echo esc_html( $pending ); ?></strong>
					<em>En bolsillos de este sitio</em>
				</div>
				<div class="peaje402-card">
					<span>Lectores humanos</span>
					<strong>$<?php echo esc_html( $d['readers']['total'] ); ?></strong>
					<em><?php echo 'bots' === $s['mode'] ? 'Lectura gratis para personas' : esc_html( $d['readers']['charges'] ) . ' artículos'; ?></em>
				</div>
			</div>
			<p class="description">La recarga CoDi es el ingreso bancario del editor. Los consumos descuentan ese saldo prepagado; nunca se suman recargas y consumos como ingresos distintos.</p>
			<h2>Últimos movimientos</h2>
			<table class="widefat striped"><thead><tr><th>Cuándo</th><th>Movimiento</th><th>Quién</th><th>Monto</th><th>Referencia</th></tr></thead><tbody>
			<?php if ( empty( $d['recent'] ) ) : ?>
				<tr><td colspan="5">Aún no hay movimientos.</td></tr>
			<?php endif; ?>
			<?php foreach ( $d['recent'] as $m ) : ?>
				<?php
				if ( 'topup' === $m['type'] ) {
					$label = 'Recarga CoDi' . ( ! empty( $m['late'] ) ? ' (conciliación tardía)' : '' );
				} elseif ( 'reread' === $m['type'] ) {
					$label = 'Relectura gratis: ' . ( $m['title'] ? $m['title'] : 'Artículo ' . $m['post_id'] );
				} else {
					$label = 'Lectura cobrada: ' . ( $m['title'] ? $m['title'] : 'Artículo ' . $m['post_id'] );
				}
				$ref_txt = ! empty( $m['ref'] ) ? $m['ref'] . ( ! empty( $m['source'] ) ? ' (' . $m['source'] . ')' : '' ) : '—';
				?>
				<tr>
					<td><?php echo esc_html( wp_date( 'j M H:i', (int) $m['at'] ) ); ?></td>
					<td><?php echo esc_html( $label ); ?></td>
					<td><?php echo esc_html( 'agent' === $m['kind'] ? 'Agente' : 'Lector' ); ?></td>
					<td>$<?php echo esc_html( $m['amount'] ); ?></td>
					<td><code><?php echo esc_html( $ref_txt ); ?></code></td>
				</tr>
			<?php endforeach; ?>
			</tbody></table>
			<?php
		}
		$posts = get_posts( array( 'numberposts' => 20, 'post_type' => Peaje402_Plugin::post_types(), 'post_status' => 'publish' ) );
		?>
		<h2>Precio por artículo</h2>
		<form method="post" action="<?php echo esc_url( admin_url( 'admin-post.php' ) ); ?>">
			<input type="hidden" name="action" value="peaje402_prices"><?php wp_nonce_field( 'peaje402_prices' ); ?>
			<table class="widefat striped"><thead><tr><th>Artículo</th><th>Precio (vacío = $<?php echo esc_html( Peaje402_Money::fmt( $s['price_cents'] ) ); ?>, 0 = gratis)</th></tr></thead><tbody>
			<?php foreach ( $posts as $p ) : ?>
				<tr><td><a href="<?php echo esc_url( get_edit_post_link( $p->ID ) ); ?>"><?php echo esc_html( get_the_title( $p ) ); ?></a></td>
					<td>$ <input type="text" class="small-text" name="prices[<?php echo esc_attr( $p->ID ); ?>]" value="<?php echo esc_attr( get_post_meta( $p->ID, Peaje402_Plugin::PRICE_META, true ) ); ?>"></td></tr>
			<?php endforeach; ?>
			</tbody></table>
			<?php submit_button( 'Guardar precios' ); ?>
		</form></div>
		<?php
	}

	// ------------------------------------------------------------- editor

	public function meta_box() {
		foreach ( Peaje402_Plugin::post_types() as $type ) {
			add_meta_box( 'peaje402', 'Peaje 402', array( $this, 'render_meta_box' ), $type, 'side' );
		}
	}

	public function render_meta_box( $post ) {
		$s = Peaje402_Plugin::settings();
		wp_nonce_field( 'peaje402_meta', 'peaje402_meta_nonce' );
		?>
		<p><label for="peaje402-price">Precio para agentes (MXN)</label><br>
		$ <input id="peaje402-price" name="peaje402_price" type="text" class="small-text" value="<?php echo esc_attr( get_post_meta( $post->ID, Peaje402_Plugin::PRICE_META, true ) ); ?>" placeholder="<?php echo esc_attr( Peaje402_Money::fmt( $s['price_cents'] ) ); ?>"></p>
		<p class="description">Vacío usa el precio general. 0 lo deja gratis. Las personas leen gratis cuando el modo es "Solo agentes".</p>
		<?php
	}

	public function save_meta( $post_id, $post ) {
		if ( ! isset( $_POST['peaje402_meta_nonce'] ) || ! wp_verify_nonce( sanitize_key( $_POST['peaje402_meta_nonce'] ), 'peaje402_meta' )
			|| ( defined( 'DOING_AUTOSAVE' ) && DOING_AUTOSAVE ) || ! current_user_can( 'edit_post', $post_id ) ) {
			return;
		}
		$value = isset( $_POST['peaje402_price'] ) ? sanitize_text_field( wp_unslash( $_POST['peaje402_price'] ) ) : '';
		update_post_meta( $post_id, Peaje402_Plugin::PRICE_META, Peaje402_Plugin::sanitize_price( $value ) );
	}
}
