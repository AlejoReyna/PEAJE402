<?php
defined( 'ABSPATH' ) || exit;

/** Dinero en centavos enteros. */
class Peaje402_Money {
	public static function to_cents( $value ) {
		$value = trim( (string) $value );
		if ( ! preg_match( '/^\d{1,7}(\.\d{1,2})?$/', $value ) ) {
			return null;
		}
		$parts = explode( '.', $value );
		$cents = (int) $parts[0] * 100;
		if ( isset( $parts[1] ) ) {
			$cents += (int) str_pad( $parts[1], 2, '0' );
		}
		return $cents;
	}

	public static function fmt( $cents ) {
		$cents = (int) $cents;
		return intdiv( $cents, 100 ) . '.' . str_pad( (string) ( $cents % 100 ), 2, '0', STR_PAD_LEFT );
	}

	/** "$5" o "$5.50" para mostrar a personas. */
	public static function human( $cents ) {
		$cents = (int) $cents;
		return '$' . ( 0 === $cents % 100 ? (string) intdiv( $cents, 100 ) : self::fmt( $cents ) );
	}
}
