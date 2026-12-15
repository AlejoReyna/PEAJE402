<?php
defined( 'ABSPATH' ) || exit;

/** HTML de un artículo a Markdown limpio, sin tema ni menú. Suficiente para lo que produce Gutenberg. */
class Peaje402_Markdown {

	public static function from_html( $html ) {
		$html = (string) $html;
		$html = preg_replace( '#<(script|style|noscript|iframe|form)[^>]*>.*?</\1>#is', '', $html );
		$html = preg_replace( '/<!--.*?-->/s', '', $html );

		$html = preg_replace_callback( '#<pre[^>]*>(?:\s*<code[^>]*>)?(.*?)(?:</code>\s*)?</pre>#is', function ( $m ) {
			return "\n\n```\n" . html_entity_decode( strip_tags( $m[1] ), ENT_QUOTES, 'UTF-8' ) . "\n```\n\n";
		}, $html );
		$html = preg_replace_callback( '#<h([1-6])[^>]*>(.*?)</h\1>#is', function ( $m ) {
			return "\n\n" . str_repeat( '#', (int) $m[1] ) . ' ' . trim( self::inline( $m[2] ) ) . "\n\n";
		}, $html );
		$html = preg_replace_callback( '#<blockquote[^>]*>(.*?)</blockquote>#is', function ( $m ) {
			$text = trim( self::inline( preg_replace( '#</p>\s*<p[^>]*>#i', "\n", $m[1] ) ) );
			return "\n\n> " . str_replace( "\n", "\n> ", $text ) . "\n\n";
		}, $html );
		$html = preg_replace_callback( '#<(ul|ol)[^>]*>(.*?)</\1>#is', function ( $m ) {
			$i     = 0;
			$items = array();
			preg_match_all( '#<li[^>]*>(.*?)</li>#is', $m[2], $li );
			foreach ( $li[1] as $item ) {
				$i++;
				$items[] = ( 'ol' === strtolower( $m[1] ) ? $i . '. ' : '- ' ) . trim( self::inline( $item ) );
			}
			return "\n\n" . implode( "\n", $items ) . "\n\n";
		}, $html );
		$html = preg_replace( '#<br\s*/?>#i', "\n", $html );
		$html = preg_replace( '#</p>|</div>|</figure>|</section>#i', "\n\n", $html );
		$html = preg_replace( '#<hr[^>]*>#i', "\n\n---\n\n", $html );

		$text = self::inline( $html );
		$text = preg_replace( "/[ \t]+\n/", "\n", $text );
		$text = preg_replace( "/\n{3,}/", "\n\n", $text );
		return trim( $text ) . "\n";
	}

	private static function inline( $html ) {
		$html = preg_replace_callback( '#<img[^>]*>#i', function ( $m ) {
			$src = preg_match( '#src=["\']([^"\']+)#i', $m[0], $s ) ? $s[1] : '';
			$alt = preg_match( '#alt=["\']([^"\']*)#i', $m[0], $a ) ? $a[1] : '';
			return $src ? '![' . $alt . '](' . $src . ')' : '';
		}, $html );
		$html = preg_replace_callback( '#<a\s[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>#is', function ( $m ) {
			$label = trim( strip_tags( $m[2] ) );
			return '' === $label ? $m[1] : '[' . $label . '](' . $m[1] . ')';
		}, $html );
		$html = preg_replace( '#<(strong|b)>(.*?)</\1>#is', '**$2**', $html );
		$html = preg_replace( '#<(em|i)>(.*?)</\1>#is', '_$2_', $html );
		$html = preg_replace( '#<code>(.*?)</code>#is', '`$1`', $html );
		return html_entity_decode( strip_tags( $html ), ENT_QUOTES | ENT_HTML5, 'UTF-8' );
	}

	/**
	 * Resumen gratis del 402: las dos primeras oraciones, máx. 280 caracteres y nunca más de una
	 * cuarta parte de las palabras del artículo (un texto corto no se regala completo en el resumen).
	 */
	public static function summary( $text, $max = 280, $share = 0.25 ) {
		$text  = trim( preg_replace( '/\s+/u', ' ', strip_tags( (string) $text ) ) );
		$words = '' === $text ? array() : preg_split( '/\s+/u', $text );
		$cap   = (int) floor( count( $words ) * $share );
		if ( $cap < 6 ) {
			return '';
		}
		if ( preg_match( '/^(.+?[.!?])\s+(.+?[.!?])(\s|$)/u', $text, $m ) ) {
			$text = $m[1] . ' ' . $m[2];
		}
		$summary_words = preg_split( '/\s+/u', $text );
		if ( count( $summary_words ) > $cap ) {
			$text = implode( ' ', array_slice( $summary_words, 0, $cap ) ) . '…';
		}
		if ( function_exists( 'mb_strlen' ) && mb_strlen( $text ) > $max ) {
			$text = rtrim( mb_substr( $text, 0, $max - 1 ) ) . '…';
		}
		return $text;
	}
}
