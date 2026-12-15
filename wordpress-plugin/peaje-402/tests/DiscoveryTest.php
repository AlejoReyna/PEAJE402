<?php
use PHPUnit\Framework\TestCase;

if ( ! defined( 'PEAJE402_VERSION' ) ) {
	define( 'PEAJE402_VERSION', '0.2.0' );
}

class DiscoveryTest extends TestCase {
	private function settings( array $over = array() ) {
		return array_merge(
			array(
				'api_url'        => 'http://backend.interno:8402',
				'public_api_url' => 'https://api.ejemplo.mx',
				'site_id'        => 'site_abc123',
				'site_secret'    => 'secreto_que_no_debe_salir',
				'webhook_secret' => 'whsec_no_debe_salir',
				'price_cents'    => 500,
				'topup_cents'    => 1000,
			),
			$over
		);
	}

	public function test_discovery_announces_scheme_prices_and_public_endpoints() {
		$doc = Peaje402_Plugin::discovery_document( $this->settings() );
		$this->assertSame( 'peaje402-codi-prepaid', $doc['protocol'] );
		$this->assertTrue( $doc['connected'] );
		$this->assertSame( '5.00', $doc['default_price'] );
		$this->assertSame( '10.00', $doc['pocket_topup'] );
		$this->assertSame( 'free', $doc['humans'] );
		$this->assertSame( 'https://api.ejemplo.mx/agents/request', $doc['endpoints']['request'] );
		$this->assertStringContainsString( 'No es un estándar global', $doc['note'] );
	}

	public function test_discovery_never_leaks_secrets_or_internal_url() {
		$json = Peaje402_X402::json( Peaje402_Plugin::discovery_document( $this->settings() ) );
		$this->assertStringNotContainsString( 'secreto_que_no_debe_salir', $json );
		$this->assertStringNotContainsString( 'whsec_', $json );
		$this->assertStringNotContainsString( 'backend.interno', $json );
	}

	public function test_discovery_when_not_connected_has_no_endpoints() {
		$doc = Peaje402_Plugin::discovery_document( $this->settings( array( 'site_id' => '' ) ) );
		$this->assertFalse( $doc['connected'] );
		$this->assertSame( '', $doc['site_id'] );
		$this->assertSame( '{}', Peaje402_X402::json( $doc['endpoints'] ) );
	}
}
