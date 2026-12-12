<?php
use PHPUnit\Framework\TestCase;

class MarkdownTest extends TestCase {
	public function test_converts_common_blocks() {
		$html = '<h2>Título</h2><p>Hola <strong>mundo</strong> y <a href="https://x.mx">enlace</a>.</p>'
			. '<ul><li>uno</li><li>dos</li></ul><ol><li>a</li></ol><blockquote><p>cita</p></blockquote>'
			. '<script>alert(1)</script><pre><code>x = 1</code></pre><p>&iquest;Qu&eacute;?</p>';
		$md = Peaje402_Markdown::from_html( $html );
		$this->assertStringContainsString( "## Título", $md );
		$this->assertStringContainsString( 'Hola **mundo** y [enlace](https://x.mx).', $md );
		$this->assertStringContainsString( "- uno\n- dos", $md );
		$this->assertStringContainsString( '1. a', $md );
		$this->assertStringContainsString( '> cita', $md );
		$this->assertStringContainsString( "```\nx = 1\n```", $md );
		$this->assertStringContainsString( '¿Qué?', $md );
		$this->assertStringNotContainsString( 'alert', $md );
	}

	public function test_summary_two_sentences() {
		$this->assertSame( 'Uno. Dos!', Peaje402_Markdown::summary( '<p>Uno. Dos! Tres.</p>' ) );
	}

	public function test_cut() {
		$html = '<p>a</p><p>b</p><p>c</p>';
		$this->assertSame( '<p>a</p><p>b</p>', Peaje402_Plugin::cut( $html, 2 ) );
		$this->assertSame( '<p>a</p>', Peaje402_Plugin::cut( '<p>a</p>' . Peaje402_Plugin::CUT_MARKER . '<p>b</p>', 2 ) );
	}
}
