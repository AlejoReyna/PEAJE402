<?php
use PHPUnit\Framework\TestCase;

class DetectorTest extends TestCase {
	private function c( array $h ) {
		return ( new Peaje402_Detector() )->classify( $h );
	}

	public function test_human_browser_is_not_agent() {
		$r = $this->c( array( 'user-agent' => 'Mozilla/5.0 (iPhone) Safari/605', 'accept' => 'text/html,*/*' ) );
		$this->assertFalse( $r['agent'] );
		$this->assertFalse( $r['free_bot'] );
	}

	public function test_known_ai_user_agents() {
		foreach ( array( 'Mozilla/5.0 (compatible; GPTBot/1.2; +https://openai.com/gptbot)', 'ClaudeBot/1.0', 'Claude-User/1.0',
			'PerplexityBot/1.0' ) as $ua ) {
			$this->assertTrue( $this->c( array( 'user-agent' => $ua ) )['agent'], $ua );
		}
	}

	public function test_search_engines_are_free() {
		$r = $this->c( array( 'user-agent' => 'Mozilla/5.0 (compatible; Googlebot/2.1)', 'accept' => 'application/json' ) );
		$this->assertTrue( $r['free_bot'] );
		$this->assertFalse( $r['agent'] );
	}

	public function test_accept_markdown_or_json_means_agent() {
		$this->assertSame( 'markdown', $this->c( array( 'user-agent' => 'curl/8', 'accept' => 'text/markdown' ) )['format'] );
		$this->assertTrue( $this->c( array( 'user-agent' => 'curl/8', 'accept' => 'application/json' ) )['agent'] );
	}

	public function test_agent_key_and_max_price() {
		$key = 'pk_agent_' . str_repeat( 'a', 32 );
		$r   = $this->c( array( 'user-agent' => 'Googlebot', 'authorization' => 'Bearer ' . $key, 'crawler-max-price' => '10.00' ) );
		$this->assertTrue( $r['agent'] );
		$this->assertSame( $key, $r['key'] );
		$this->assertSame( '10.00', $r['max_price'] );
	}

	public function test_bad_key_ignored() {
		$r = $this->c( array( 'authorization' => 'Bearer sk_live_123' ) );
		$this->assertNull( $r['key'] );
		$this->assertNull( $this->c( array( 'crawler-max-price' => 'diez' ) )['max_price'] );
	}

	public function test_scoped_grant_and_fallback_header() {
		$grant = 'pk_grant_' . str_repeat( 'g', 28 );
		$r1    = $this->c( array( 'authorization' => 'Bearer ' . $grant ) );
		$this->assertTrue( $r1['agent'] );
		$this->assertSame( $grant, $r1['key'] );

		$r2 = $this->c( array( 'x-peaje-authorization' => 'Bearer ' . $grant, 'accept' => 'text/markdown' ) );
		$this->assertTrue( $r2['agent'] );
		$this->assertSame( $grant, $r2['key'] );
		$this->assertSame( 'markdown', $r2['format'] );
	}

	public function test_zero_max_price_parsed() {
		$r = $this->c( array( 'crawler-max-price' => '0' ) );
		$this->assertTrue( $r['agent'] );
		$this->assertSame( '0', $r['max_price'] );
	}

	public function test_parse_list() {
		$this->assertSame( array( 'A', 'B', 'C' ), Peaje402_Detector::parse_list( " A\r\nB,, C\n" ) );
	}
}
