<?php
use PHPUnit\Framework\TestCase;

class X402Test extends TestCase {
	public function test_payment_required_shape() {
		$post = array( 'id' => '99', 'title' => 'Hola', 'url' => 'https://blog.test/hola/', 'summary' => 'Dos líneas.' );
		$site = array( 'site_id' => 'site_abc', 'api_url' => 'http://backend:8402/', 'public_api_url' => 'https://api.test/', 'pocket_topup_cents' => 1000 );
		$r    = Peaje402_X402::payment_required( $post, $site, 500 );
		$this->assertSame( 402, $r['status'] );
		$this->assertSame( '5.00', $r['headers']['crawler-price'] );
		$body = json_decode( $r['body'], true );
		$this->assertSame( $body, json_decode( base64_decode( $r['headers']['PAYMENT-REQUIRED'] ), true ) );
		$this->assertSame( 2, $body['x402Version'] );
		$a = $body['accepts'][0];
		$this->assertSame( array( 'codi-prepaid', 'codi:mx', '5.00', 'MXN', 'site_abc' ),
			array( $a['scheme'], $a['network'], $a['amount'], $a['asset'], $a['payTo'] ) );
		$this->assertSame( 'https://api.test/agents/request', $a['extra']['request_endpoint'] );
		$this->assertSame( '99', $a['extra']['post_id'] );
		$this->assertSame( '10.00', $a['extra']['pocket_topup'] );
		$this->assertStringNotContainsString( 'pip install peaje402', $a['extra']['client'] );
		$this->assertSame( 'Dos líneas.', $body['resource']['description'] );
	}

	public function test_money() {
		$this->assertSame( 550, Peaje402_Money::to_cents( '5.5' ) );
		$this->assertSame( 5, Peaje402_Money::to_cents( '0.05' ) );
		$this->assertNull( Peaje402_Money::to_cents( '-1' ) );
		$this->assertSame( '0.01', Peaje402_Money::fmt( 1 ) );
		$this->assertSame( '$5', Peaje402_Money::human( 500 ) );
		$this->assertSame( '$5.50', Peaje402_Money::human( 550 ) );
	}
}
