<?php
// Las clases puras del plugin se prueban sin WordPress.
define( 'ABSPATH', __DIR__ . '/' );
$base = dirname( __DIR__ ) . '/includes/';
foreach ( array( 'money', 'detector', 'x402', 'markdown', 'backend', 'gate', 'plugin' ) as $f ) {
	require_once $base . 'class-' . $f . '.php';
}

class Peaje402_Fake_Transport implements Peaje402_Transport {
	public $calls = array();
	public $responses = array();

	public function request( $method, $url, array $headers, $body, $timeout ) {
		$this->calls[] = compact( 'method', 'url', 'headers', 'body' );
		$next = array_shift( $this->responses );
		return null === $next ? null : array( 'status' => $next[0], 'body' => json_encode( $next[1] ) );
	}
}
