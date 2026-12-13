<?php
/**
 * Siembra idempotente en WordPress real (ejecutado vía WP-CLI `wp eval-file`).
 *
 * 1. Instala y activa el ZIP limpio `dist/peaje-402.zip` (realizado previamente por seed-wordpress.sh).
 * 2. Conecta el plugin al backend local mediante Peaje402_Backend::register (sin escribir credenciales a mano).
 * 3. Crea o actualiza exactamente 3 artículos editoriales ficticios de Monterrey (Crónica Regia):
 *    - Artículo A ($5.00): Ruta gastronómica y cultural en Barrio Antiguo este sábado
 *    - Artículo B ($5.00): Festival de cine independiente y café en Parque Fundidora
 *    - Artículo C ($8.00): Guía premium de senderismo y miradores en Chipinque con transporte privado
 * 4. Verifica que el sitio responde diagnóstico HTTP 200 y entrega el catálogo al host por stdout.
 */

if ( ! defined( 'ABSPATH' ) ) {
	fwrite( STDERR, "Ejecuta este script con wp eval-file.\n" );
	exit( 1 );
}

$api_internal = getenv( 'PEAJE_WP_BACKEND_INTERNAL' ) ?: 'http://backend:8402';
$api_public   = getenv( 'PEAJE_WP_BACKEND_PUBLIC' ) ?: 'http://127.0.0.1:8402';
$reg_token    = (string) getenv( 'PEAJE402_REG_TOKEN' );
$wh_secret    = (string) getenv( 'PEAJE_DEMO_WHSEC' );
if ( '' === $reg_token || 0 !== strpos( $wh_secret, 'whsec_' ) ) {
	fwrite( STDERR, "Faltan credenciales sintéticas locales: ejecuta make demo (scripts/demo-secrets.sh).\n" );
	exit( 1 );
}

// 1. Verificar si el sitio ya está conectado y alcanzable en el backend actual.
$s         = Peaje402_Plugin::settings();
$connected = false;
if ( ! empty( $s['site_id'] ) && '' !== (string) get_option( Peaje402_Plugin::SECRET_OPTION, '' ) ) {
	$diag = Peaje402_Plugin::backend( $s )->diagnostics();
	if ( 200 === $diag['status'] && ! empty( $diag['data']['ok'] ) ) {
		$connected = true;
	}
}

if ( ! $connected ) {
	$backend = new Peaje402_Backend( $api_internal, '', '', new Peaje402_WP_Transport() );
	$res     = $backend->register(
		array(
			'name'           => 'Crónica Regia · Demo Peaje 402',
			'url'            => home_url( '/' ),
			'pey_api_key'    => 'sk_sim_cronica_regia_demo',
			'webhook_secret' => $wh_secret,
		),
		$reg_token
	);
	if ( 201 !== $res['status'] || empty( $res['data']['site_id'] ) ) {
		fwrite( STDERR, 'Error al registrar el sitio en el backend: ' . wp_json_encode( $res ) . "\n" );
		exit( 1 );
	}
	$s['api_url']            = $api_internal;
	$s['public_api_url']     = $api_public;
	$s['site_id']            = $res['data']['site_id'];
	$s['webhook_url']        = $res['data']['webhook_url'];
	$s['webhook_configured'] = ! empty( $res['data']['webhook_configured'] );
	$s['mode']               = 'bots';
	$s['price_cents']        = 500;
	$s['topup_cents']        = 1000;
	update_option( Peaje402_Plugin::OPTION, $s, false );
	update_option( Peaje402_Plugin::SECRET_OPTION, $res['data']['site_secret'], false );
}

// 2. Artículos editoriales ficticios de Monterrey (idempotentes por slug).
$articles = array(
	array(
		'key'     => 'A',
		'slug'    => 'ruta-barrio-antiguo-sabado',
		'price'   => '5.00',
		'title'   => 'Ruta gastronómica y cultural en Barrio Antiguo este sábado',
		'excerpt' => 'Guía local de Crónica Regia (edición ficticia) con horarios, precios y paradas en Barrio Antiguo, Monterrey.',
		'content' => <<<'HTML'
<p><em>Nota editorial: contenido ficticio de demostración publicado por Crónica Regia (Monterrey) para probar Peaje 402.</em></p>
<p>El sábado arranca una nueva edición de <strong>Sabores y Galerías de Barrio Antiguo</strong>, un recorrido a pie pensado para quienes buscan combinar cocina norestense, panadería artesanal y talleres abiertos sin salir del centro de Monterrey.</p>
<h2>Datos prácticos del plan</h2>
<ul>
<li><strong>Evento:</strong> Sabores y Galerías de Barrio Antiguo</li>
<li><strong>Horario de inicio:</strong> 10:30 h</li>
<li><strong>Costo del boleto:</strong> $220 MXN por persona</li>
<li><strong>Sede:</strong> Plaza del Chorro, calle Morelos 912, Barrio Antiguo, Monterrey</li>
<li><strong>Incluye:</strong> 3 degustaciones locales y acceso a 4 galerías independientes</li>
</ul>
<h2>Qué destaca esta semana</h2>
<p>A las 11:15 h abre el taller de grabado en linóleo dirigido por la artista local ficticia <strong>Valeria Garza</strong> en Casa Morelos, seguido por una charla sobre café de olla de la Sierra Madre. Para personas que leen desde navegador, este artículo completo es gratis; los agentes de IA compatibles pagan $5.00 MXN para obtener esta ficha estructurada.</p>
HTML
	),
	array(
		'key'     => 'B',
		'slug'    => 'cine-y-cafe-parque-fundidora',
		'price'   => '5.00',
		'title'   => 'Festival de cine independiente y café en Parque Fundidora',
		'excerpt' => 'Programación ficticia de Crónica Regia con boletos, horario de apertura y barras participantes en Nave Lewis.',
		'content' => <<<'HTML'
<p><em>Nota editorial: contenido ficticio de demostración publicado por Crónica Regia (Monterrey) para probar Peaje 402.</em></p>
<p>La tarde del sábado reúne a realizadores locales y tostadores independientes en la <strong>Muestra Norte de Cine y Café de Especialidad</strong>, instalada dentro de la Nave Lewis del Parque Fundidora.</p>
<h2>Datos prácticos del plan</h2>
<ul>
<li><strong>Evento:</strong> Muestra Norte de Cine y Café de Especialidad</li>
<li><strong>Horario de inicio:</strong> 16:00 h</li>
<li><strong>Costo del boleto:</strong> $180 MXN por persona</li>
<li><strong>Sede:</strong> Nave Lewis, Parque Fundidora, Av. Fundidora y Adolfo Prieto, Monterrey</li>
<li><strong>Incluye:</strong> 2 funciones de cortometrajes regiomontanos y una bebida filtrada</li>
</ul>
<h2>Curaduría y productores</h2>
<p>La barra principal corre a cargo de la marca ficticia <strong>Tostadores del Obispado</strong>, acompañada por un conversatorio con el director ficticio <strong>Mateo Treviño</strong> al terminar la segunda función. La lectura humana en web es gratuita y el acceso estructurado para agentes cuesta $5.00 MXN.</p>
HTML
	),
	array(
		'key'     => 'C',
		'slug'    => 'senderismo-premium-chipinque',
		'price'   => '8.00',
		'title'   => 'Guía premium de senderismo y miradores en Chipinque con transporte privado',
		'excerpt' => 'Reporte editorial ficticio de Crónica Regia de mayor precio ($8.00 MXN para agentes) sobre recorridos guiados en Chipinque.',
		'content' => <<<'HTML'
<p><em>Nota editorial: contenido ficticio de demostración publicado por Crónica Regia (Monterrey) para probar Peaje 402.</em></p>
<p>Para quienes prefieren madrugar en la sierra, el operador ficticio <strong>Senderos del Noreste</strong> organiza el <strong>Ascenso Guiado al Mirador Copete de las Águilas</strong> en el Parque Ecológico Chipinque.</p>
<h2>Datos prácticos del plan</h2>
<ul>
<li><strong>Evento:</strong> Ascenso Guiado al Mirador Copete de las Águilas</li>
<li><strong>Horario de inicio:</strong> 06:45 h</li>
<li><strong>Costo del boleto:</strong> $690 MXN por persona</li>
<li><strong>Sede:</strong> Caseta principal del Parque Ecológico Chipinque, San Pedro Garza García</li>
<li><strong>Incluye:</strong> Transporte redondo desde el Obispado, guía certificado y desayuno ligero</li>
</ul>
<h2>Por qué cuesta $8.00 MXN para agentes</h2>
<p>Este reporte incluye mapas de elevación y bitácora detallada de clima, por lo que el editor fijó un precio de $8.00 MXN para agentes de IA. Si un agente tiene un tope de $5.00 MXN por artículo, debe respetar esa regla y rechazar la fuente antes de gastar.</p>
HTML
	),
);

$catalog_articles = array();
foreach ( $articles as $a ) {
	$existing = get_page_by_path( $a['slug'], OBJECT, 'post' );
	$post_arr = array(
		'post_title'   => $a['title'],
		'post_name'    => $a['slug'],
		'post_excerpt' => $a['excerpt'],
		'post_content' => $a['content'],
		'post_status'  => 'publish',
		'post_type'    => 'post',
	);
	if ( $existing ) {
		$post_arr['ID'] = $existing->ID;
		$post_id        = wp_update_post( $post_arr, true );
	} else {
		$post_id = wp_insert_post( $post_arr, true );
	}
	if ( is_wp_error( $post_id ) ) {
		fwrite( STDERR, 'Error creando post ' . $a['slug'] . ': ' . $post_id->get_error_message() . "\n" );
		exit( 1 );
	}
	update_post_meta( $post_id, Peaje402_Plugin::PRICE_META, $a['price'] );
	$catalog_articles[ $a['key'] ] = array(
		'key'     => $a['key'],
		'post_id' => (string) $post_id,
		'slug'    => $a['slug'],
		'title'   => $a['title'],
		'price'   => $a['price'],
		'url'     => get_permalink( $post_id ),
	);
}

// 3. Limpiar post "Hello world!" por defecto si existe para dejar el blog limpio.
$hello = get_page_by_path( 'hello-world', OBJECT, 'post' );
if ( $hello && 'publish' === $hello->post_status ) {
	wp_trash_post( $hello->ID );
}

// 4. Comprobar diagnóstico real de WordPress -> Backend.
$diag = Peaje402_Plugin::backend( $s )->diagnostics();
if ( 200 !== $diag['status'] || empty( $diag['data']['ok'] ) ) {
	fwrite( STDERR, 'Diagnóstico fallido tras sembrar: ' . wp_json_encode( $diag ) . "\n" );
	exit( 1 );
}

$state = array(
	'site_id'        => $s['site_id'],
	'site_secret'    => (string) get_option( Peaje402_Plugin::SECRET_OPTION, '' ),
	'site_name'      => 'Crónica Regia · Demo Peaje 402',
	'wp_url'         => rtrim( home_url( '/' ), '/' ),
	'api_public_url' => $api_public,
	'webhook_url'    => $s['webhook_url'],
	'articles'       => $catalog_articles,
);

// El host guarda el catálogo con permisos 0600 (ver seed-wordpress.sh).
echo 'PEAJE_CATALOG ' . base64_encode( wp_json_encode( $state, JSON_PRETTY_PRINT | JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES ) . "\n" ) . "\n";

echo "SEED_OK site_id={$s['site_id']} posts=" . count( $catalog_articles ) . "\n";
