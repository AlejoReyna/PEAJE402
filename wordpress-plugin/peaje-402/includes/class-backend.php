<?php
defined( 'ABSPATH' ) || exit;

/** Transporte HTTP. En WordPress usa wp_remote_request; en pruebas, uno falso o cURL. */
interface Peaje402_Transport {
	/** @return array{status:int, body:string}|null  null si no hubo respuesta. */
	public function request( $method, $url, array $headers, $body, $timeout );
}

class Peaje402_WP_Transport implements Peaje402_Transport {
	public function request( $method, $url, array $headers, $body, $timeout ) {
		$res = wp_remote_request( $url, array(
			'method'      => $method,
			'headers'     => $headers,
			'body'        => '' === $body ? null : $body,
			'timeout'     => $timeout,
			'redirection' => 0,
		) );
		if ( is_wp_error( $res ) ) {
			return null;
		}
		return array( 'status' => (int) wp_remote_retrieve_response_code( $res ), 'body' => (string) wp_remote_retrieve_body( $res ) );
	}
}

class Peaje402_Curl_Transport implements Peaje402_Transport {
	public function request( $method, $url, array $headers, $body, $timeout ) {
		$ch    = curl_init( $url );
		$lines = array();
		foreach ( $headers as $k => $v ) {
			$lines[] = $k . ': ' . $v;
		}
		curl_setopt_array( $ch, array(
			CURLOPT_CUSTOMREQUEST  => $method,
			CURLOPT_HTTPHEADER     => $lines,
			CURLOPT_RETURNTRANSFER => true,
			CURLOPT_TIMEOUT        => $timeout,
			CURLOPT_FOLLOWLOCATION => false,
		) );
		if ( '' !== $body ) {
			curl_setopt( $ch, CURLOPT_POSTFIELDS, $body );
		}
		$out    = curl_exec( $ch );
		$status = (int) curl_getinfo( $ch, CURLINFO_HTTP_CODE );
		curl_close( $ch );
		return false === $out ? null : array( 'status' => $status, 'body' => (string) $out );
	}
}

/**
 * Cliente del backend de Peaje 402. Las llamadas del sitio van firmadas con HMAC del secreto del sitio:
 * X-Peaje-Signature = hex(HMAC-SHA256(secreto, "ts.METHOD.path.body")).
 */
class Peaje402_Backend {
	/** @var string */
	private $api_url;
	/** @var string */
	private $site_id;
	/** @var string */
	private $site_secret;
	/** @var Peaje402_Transport */
	private $transport;
	/** @var callable|null */
	private $clock;

	public function __construct( $api_url, $site_id, $site_secret, Peaje402_Transport $transport, $clock = null ) {
		$this->api_url     = rtrim( (string) $api_url, '/' );
		$this->site_id     = (string) $site_id;
		$this->site_secret = (string) $site_secret;
		$this->transport   = $transport;
		$this->clock       = $clock;
	}

	public static function signature( $secret, $timestamp, $method, $path, $body ) {
		return hash_hmac( 'sha256', $timestamp . '.' . strtoupper( $method ) . '.' . $path . '.' . $body, $secret );
	}

	public function is_connected() {
		return '' !== $this->api_url && '' !== $this->site_id && '' !== $this->site_secret;
	}

	public function health() {
		if ( '' === $this->api_url ) {
			return array( 'status' => 0, 'data' => array( 'error' => 'missing_api_url' ) );
		}
		return $this->send( 'GET', '/health', array( 'Accept' => 'application/json' ), '' );
	}

	public function diagnostics() {
		return $this->signed( 'GET', '/sites/me/diagnostics', null );
	}

	public function charge( $account_key, $post_id, $price_cents, $max_price = null, $title = '' ) {
		$body = array( 'account_key' => $account_key, 'post_id' => (string) $post_id,
			'price' => Peaje402_Money::fmt( $price_cents ), 'title' => $title );
		if ( null !== $max_price ) {
			$body['max_price'] = $max_price;
		}
		return $this->signed( 'POST', '/charge', $body );
	}

	public function unlocked( $account_key, $post_id ) {
		return $this->signed( 'POST', '/unlocked', array( 'account_key' => $account_key, 'post_id' => (string) $post_id ) );
	}

	public function reader_request( $phone, $amount_cents ) {
		return $this->signed( 'POST', '/readers/request', array( 'phone' => $phone, 'amount' => Peaje402_Money::fmt( $amount_cents ) ) );
	}

	public function reader_request_status( $request_id ) {
		if ( ! preg_match( '/^req_[0-9a-f]{28}$/', (string) $request_id ) ) {
			return array( 'status' => 400, 'data' => array( 'error' => 'invalid_request' ) );
		}
		return $this->signed( 'GET', '/readers/request/' . $request_id, null );
	}

	public function stats() {
		return $this->signed( 'GET', '/sites/me/stats', null );
	}

	public function review() {
		return $this->signed( 'GET', '/sites/me/review', null );
	}

	public function reconcile( $request_id, $transaction_id = '' ) {
		if ( ! preg_match( '/^req_[0-9a-f]{28}$/', (string) $request_id ) ) {
			return array( 'status' => 400, 'data' => array() );
		}
		$body = array();
		if ( '' !== (string) $transaction_id ) {
			$body['transaction_id'] = (string) $transaction_id;
		}
		return $this->signed( 'POST', '/sites/me/review/' . $request_id . '/reconcile', $body );
	}

	public function update_site( array $fields ) {
		return $this->signed( 'POST', '/sites/me', $fields );
	}

	/** Alta del sitio. No va firmada: el sitio todavía no tiene secreto. */
	public function register( array $fields, $registration_token = '' ) {
		$headers = array( 'Content-Type' => 'application/json' );
		if ( '' !== $registration_token ) {
			$headers['X-Peaje-Registration-Token'] = $registration_token;
		}
		return $this->send( 'POST', '/sites', $headers, Peaje402_X402::json( $fields ) );
	}

	private function signed( $method, $path, $body ) {
		$raw     = null === $body ? '' : Peaje402_X402::json( $body );
		$ts      = (string) ( $this->clock ? call_user_func( $this->clock ) : time() );
		$base    = (string) parse_url( $this->api_url, PHP_URL_PATH );
		$headers = array(
			'Content-Type'      => 'application/json',
			'X-Peaje-Site'      => $this->site_id,
			'X-Peaje-Timestamp' => $ts,
			'X-Peaje-Signature' => self::signature( $this->site_secret, $ts, $method, rtrim( $base, '/' ) . $path, $raw ),
		);
		return $this->send( $method, $path, $headers, $raw );
	}

	/** @return array{status:int, data:array} status 0 si el backend no respondió. */
	private function send( $method, $path, array $headers, $raw ) {
		$headers['User-Agent'] = 'Peaje402-WordPress/' . ( defined( 'PEAJE402_VERSION' ) ? PEAJE402_VERSION : 'dev' );
		$res = $this->transport->request( $method, $this->api_url . $path, $headers, $raw, 8 );
		if ( null === $res ) {
			return array( 'status' => 0, 'data' => array( 'error' => 'backend_unreachable' ) );
		}
		$data = json_decode( $res['body'], true );
		return array( 'status' => $res['status'], 'data' => is_array( $data ) ? $data : array() );
	}
}
