<?php
/**
 * Blog falso para probar el plugin sin WordPress: usa las mismas clases (detector, 402, backend, gate).
 *
 *   PEAJE402_API_URL=http://127.0.0.1:8402 PEAJE402_SITE_ID=site_... PEAJE402_SITE_SECRET=ss_... \
 *     php -S 127.0.0.1:8080 wordpress-plugin/dev/harness.php
 */
define( 'ABSPATH', __DIR__ . '/' );
define( 'PEAJE402_VERSION', 'harness' );
$inc = dirname( __DIR__ ) . '/peaje-402/includes/';
foreach ( array( 'money', 'detector', 'x402', 'markdown', 'backend', 'gate' ) as $f ) {
	require_once $inc . 'class-' . $f . '.php';
}

$posts = array(
	'/2026/12/precios-de-la-tortilla/' => array( 'id' => '101', 'price' => 500, 'title' => 'Por qué subió la tortilla en Monterrey',
		'html' => '<p>El kilo de tortilla subió 12% en un año. Esto es lo que pasó con el maíz.</p><h2>El maíz</h2><p>La sequía en Sinaloa recortó la cosecha.</p><ul><li>Menos agua</li><li>Más diésel</li></ul><p>Fin del <strong>artículo</strong>.</p>' ),
	'/2026/12/gratis/' => array( 'id' => '102', 'price' => 0, 'title' => 'Artículo gratis', 'html' => '<p>Este es gratis.</p>' ),
);

$path = parse_url( $_SERVER['REQUEST_URI'], PHP_URL_PATH );
if ( ! isset( $posts[ $path ] ) ) {
	http_response_code( 404 );
	echo 'no existe';
	return true;
}
$p       = $posts[ $path ];
$headers = array_change_key_case( getallheaders(), CASE_LOWER );
$base    = 'http://' . $_SERVER['HTTP_HOST'];
$backend = new Peaje402_Backend( getenv( 'PEAJE402_API_URL' ), getenv( 'PEAJE402_SITE_ID' ), getenv( 'PEAJE402_SITE_SECRET' ),
	new Peaje402_Curl_Transport() );
$gate    = new Peaje402_Gate( new Peaje402_Detector(), $backend, array(
	'site_id'            => getenv( 'PEAJE402_SITE_ID' ),
	'api_url'            => getenv( 'PEAJE402_API_URL' ),
	'public_api_url'     => getenv( 'PEAJE402_PUBLIC_API_URL' ) ?: getenv( 'PEAJE402_API_URL' ),
	'pocket_topup_cents' => 5000,
) );
$res     = $gate->handle( $headers, array(
	'id' => $p['id'], 'title' => $p['title'], 'url' => $base . $path, 'price_cents' => $p['price'],
	'summary' => Peaje402_Markdown::summary( $p['html'] ),
	'markdown' => function () use ( $p ) {
		return Peaje402_Markdown::from_html( $p['html'] );
	},
) );
if ( null === $res ) {
	header( 'Content-Type: text/html; charset=utf-8' );
	echo '<html><body><h1>' . htmlspecialchars( $p['title'] ) . '</h1>' . $p['html'] . '</body></html>';
	return true;
}
http_response_code( $res['status'] );
foreach ( $res['headers'] as $k => $v ) {
	header( $k . ': ' . $v );
}
echo $res['body'];
return true;
