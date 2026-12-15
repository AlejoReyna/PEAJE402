<?php
use PHPUnit\Framework\TestCase;

class GateTest extends TestCase {
	const KEY = 'pk_agent_abcdefghijklmnopqrstuvwx';

	private $transport;

	private function gate() {
		$this->transport = new Peaje402_Fake_Transport();
		$backend = new Peaje402_Backend( 'https://api.test', 'site_1', 'ss_secret', $this->transport, function () {
			return 1765500000;
		} );
		return new Peaje402_Gate( new Peaje402_Detector(), $backend,
			array( 'site_id' => 'site_1', 'api_url' => 'https://api.test', 'pocket_topup_cents' => 5000 ) );
	}

	private function post( $price = 500 ) {
		return array( 'id' => '42', 'title' => 'Artículo', 'url' => 'https://blog.test/a/', 'summary' => 'Resumen.',
			'price_cents' => $price, 'markdown' => function () {
				return "Texto completo.\n";
			} );
	}

	public function test_humans_and_free_posts_pass() {
		$g = $this->gate();
		$this->assertNull( $g->handle( array( 'user-agent' => 'Mozilla/5.0' ), $this->post() ) );
		$this->assertNull( $g->handle( array( 'user-agent' => 'GPTBot' ), $this->post( 0 ) ) );
		$this->assertEmpty( $this->transport->calls );
	}

	public function test_agent_without_key_gets_402() {
		$r = $this->gate()->handle( array( 'user-agent' => 'ClaudeBot' ), $this->post() );
		$this->assertSame( 402, $r['status'] );
		$this->assertEmpty( $this->transport->calls );
	}

	public function test_agent_with_key_is_charged_and_gets_markdown() {
		$g = $this->gate();
		$this->transport->responses[] = array( 200, array( 'ok' => true, 'charged' => '5.00', 'balance' => '45.00' ) );
		$r = $g->handle( array( 'authorization' => 'Bearer ' . self::KEY, 'accept' => 'text/markdown', 'crawler-max-price' => '10' ), $this->post() );
		$this->assertSame( 200, $r['status'] );
		$this->assertSame( '5.00', $r['headers']['crawler-charged'] );
		$this->assertStringStartsWith( "# Artículo\n\n<https://blog.test/a/>\n\nTexto completo.", $r['body'] );

		$call = $this->transport->calls[0];
		$this->assertSame( 'https://api.test/charge', $call['url'] );
		$body = json_decode( $call['body'], true );
		$this->assertSame( array( self::KEY, '42', '5.00', '10' ), array( $body['account_key'], $body['post_id'], $body['price'], $body['max_price'] ) );
		// La firma es la misma que verifica el backend en Python (keys.sign).
		$this->assertSame( Peaje402_Backend::signature( 'ss_secret', '1765500000', 'POST', '/charge', $call['body'] ),
			$call['headers']['X-Peaje-Signature'] );
	}

	public function test_json_format() {
		$g = $this->gate();
		$this->transport->responses[] = array( 200, array( 'ok' => true, 'charged' => '0.00', 'balance' => '45.00', 'already_paid' => true ) );
		$r = $g->handle( array( 'authorization' => 'Bearer ' . self::KEY, 'accept' => 'application/json' ), $this->post() );
		$data = json_decode( $r['body'], true );
		$this->assertSame( 'Texto completo.' . "\n", $data['markdown'] );
		$this->assertSame( '0.00', $data['charged'] );
	}

	public function test_no_pocket_returns_402_with_reason() {
		$g = $this->gate();
		$this->transport->responses[] = array( 200, array( 'ok' => false, 'reason' => 'no_pocket', 'balance' => '0.00', 'pocket_topup' => '50.00' ) );
		$r = $g->handle( array( 'authorization' => 'Bearer ' . self::KEY ), $this->post() );
		$this->assertSame( 402, $r['status'] );
		$this->assertSame( 'no_pocket', json_decode( $r['body'], true )['accepts'][0]['extra']['reason'] );
	}

	public function test_over_max_price_skips_backend() {
		$r = $this->gate()->handle( array( 'authorization' => 'Bearer ' . self::KEY, 'crawler-max-price' => '4.00' ), $this->post() );
		$this->assertSame( 'over_max_price', json_decode( $r['body'], true )['accepts'][0]['extra']['reason'] );
		$this->assertEmpty( $this->transport->calls );
	}

	public function test_zero_max_price_blocks_paid_article_without_backend() {
		$r = $this->gate()->handle( array( 'crawler-max-price' => '0' ), $this->post() );
		$this->assertSame( 402, $r['status'] );
		$this->assertSame( 'over_max_price', json_decode( $r['body'], true )['accepts'][0]['extra']['reason'] );
		$this->assertEmpty( $this->transport->calls );
	}

	public function test_cache_and_vary_headers_present_on_402_and_200() {
		$g = $this->gate();
		$r402 = $g->handle( array( 'accept' => 'text/markdown' ), $this->post() );
		$this->assertStringContainsString( 'no-store', $r402['headers']['Cache-Control'] );
		$this->assertSame( 'no-cache', $r402['headers']['Pragma'] );
		$this->assertSame( 'Accept, User-Agent, Authorization', $r402['headers']['Vary'] );

		$grant = 'pk_grant_' . str_repeat( 'z', 28 );
		$this->transport->responses[] = array( 200, array( 'ok' => true, 'charged' => '5.00', 'balance' => '5.00' ) );
		$r200 = $g->handle( array( 'authorization' => 'Bearer ' . $grant, 'accept' => 'text/markdown' ), $this->post() );
		$this->assertSame( 200, $r200['status'] );
		$this->assertStringContainsString( 'no-store', $r200['headers']['Cache-Control'] );
		$this->assertSame( 'Accept, User-Agent, Authorization', $r200['headers']['Vary'] );
		$this->assertSame( '42', $r200['headers']['X-Peaje-Post'] );
	}

	public function test_backend_diagnostics_signed_call() {
		$transport = new Peaje402_Fake_Transport();
		$transport->responses[] = array( 200, array( 'ok' => true, 'simulation' => true ) );
		$backend = new Peaje402_Backend( 'https://api.test', 'site_1', 'ss_secret', $transport, function () {
			return 1765500000;
		} );
		$res = $backend->diagnostics();
		$this->assertSame( 200, $res['status'] );
		$this->assertSame( 'https://api.test/sites/me/diagnostics', $transport->calls[0]['url'] );
		$this->assertNotEmpty( $transport->calls[0]['headers']['X-Peaje-Signature'] );
	}

	public function test_backend_down_returns_503() {
		$r = $this->gate()->handle( array( 'authorization' => 'Bearer ' . self::KEY ), $this->post() );
		$this->assertSame( 503, $r['status'] );
	}

	public function test_signature_vector_matches_python() {
		// Mismo vector que backend/tests/test_units.py::test_site_signature_vector
		$this->assertSame( '9c20c4cea5c721feb175a85a479120256d7bc004401ed29772f7cf6a476eedfe',
			Peaje402_Backend::signature( 'ss_x', '1765500000', 'post', '/charge', '{"a":1}' ) );
	}

	public function test_content_failure_never_charges() {
		$g = $this->gate();
		$post = $this->post();
		$post['markdown'] = function () {
			throw new RuntimeException( 'plantilla rota' );
		};
		$r = $g->handle( array( 'authorization' => 'Bearer ' . self::KEY ), $post );
		$this->assertSame( 503, $r['status'] );
		$this->assertSame( 'content_unavailable', json_decode( $r['body'], true )['error'] );
		$this->assertSame( '0.00', json_decode( $r['body'], true )['charged'] );
		$this->assertEmpty( $this->transport->calls, 'no debe cobrar si el contenido no está listo' );
	}

	public function test_empty_content_never_charges() {
		$g = $this->gate();
		$post = $this->post();
		$post['markdown'] = function () {
			return "  \n";
		};
		$r = $g->handle( array( 'authorization' => 'Bearer ' . self::KEY ), $post );
		$this->assertSame( 503, $r['status'] );
		$this->assertEmpty( $this->transport->calls );
	}

	public function test_content_is_prepared_before_charge_and_versioned() {
		$g = $this->gate();
		$order = array();
		$post = $this->post();
		$transport = $this->transport;
		$post['markdown'] = function () use ( &$order, $transport ) {
			$order[] = 'markdown:' . count( $transport->calls );
			return "Texto completo.\n";
		};
		$this->transport->responses[] = array( 200, array( 'ok' => true, 'charged' => '5.00', 'balance' => '5.00' ) );
		$r = $g->handle( array( 'authorization' => 'Bearer ' . self::KEY ), $post );
		$this->assertSame( array( 'markdown:0' ), $order, 'el Markdown se genera antes de llamar a /charge' );
		$this->assertSame( 200, $r['status'] );
		$this->assertMatchesRegularExpression( '/^sha256:[0-9a-f]{16}$/', $r['headers']['X-Peaje-Content-Version'] );
		$this->assertStringContainsString( 'private', $r['headers']['Cache-Control'] );
	}

	public function test_backend_failure_after_prepare_returns_retryable_error() {
		$g = $this->gate();
		$this->transport->responses[] = array( 0, null );
		$r = $g->handle( array( 'authorization' => 'Bearer ' . self::KEY ), $this->post() );
		$this->assertSame( 503, $r['status'] );
		$this->assertSame( 'payment_backend_unavailable', json_decode( $r['body'], true )['error'] );
	}
}
