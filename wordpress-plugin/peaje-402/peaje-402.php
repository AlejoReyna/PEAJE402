<?php
/**
 * Plugin Name:       Peaje 402
 * Plugin URI:        https://github.com/AlejoReyna/peaje-402
 * Description:       Cobra en pesos por artículo a agentes de IA compatibles mediante HTTP 402 (esquema codi-prepaid) y CoDi vía pey. Las personas siguen leyendo gratis por defecto.
 * Version:           0.2.0
 * Requires at least: 6.2
 * Requires PHP:      7.4
 * Author:            Alexis Reyna
 * License:           GPL-2.0-or-later
 * Text Domain:       peaje-402
 */

defined( 'ABSPATH' ) || exit;

define( 'PEAJE402_VERSION', '0.2.0' );
define( 'PEAJE402_FILE', __FILE__ );
define( 'PEAJE402_DIR', plugin_dir_path( __FILE__ ) );
define( 'PEAJE402_URL', plugin_dir_url( __FILE__ ) );

require_once PEAJE402_DIR . 'includes/class-money.php';
require_once PEAJE402_DIR . 'includes/class-detector.php';
require_once PEAJE402_DIR . 'includes/class-x402.php';
require_once PEAJE402_DIR . 'includes/class-markdown.php';
require_once PEAJE402_DIR . 'includes/class-backend.php';
require_once PEAJE402_DIR . 'includes/class-gate.php';
require_once PEAJE402_DIR . 'includes/class-plugin.php';
require_once PEAJE402_DIR . 'includes/class-admin.php';

Peaje402_Plugin::instance()->boot();
if ( is_admin() ) {
	Peaje402_Admin::instance()->boot();
}
