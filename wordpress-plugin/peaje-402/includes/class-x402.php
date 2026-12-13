<?php
defined( 'ABSPATH' ) || exit;

/**
 * Arma la respuesta HTTP 402 con el esquema propio "codi-prepaid" (inspirado en x402),
 * más los encabezados crawler-* para anunciar precio y condiciones al cliente compatible.
 */
class Peaje402_X402 {
	const SCHEME  = 'codi-prepaid';
	const NETWORK = 'codi:mx';

	/**
	 * @param array  $post    id, title, url, summary.
	 * @param array  $site    site_id, api_url, public_api_url (opcional), pocket_topup_cents.
	 * @param int    $price   centavos.
	 * @param string $reason  payment_required | no_pocket | insufficient_pocket | daily_cap | over_max_price | over_max_article | bad_key | grant_revoked | grant_expired | grant_scope_mismatch.
	 * @return array{status:int, headers:array, body:string}
	 */
	public static function payment_required( array $post, array $site, $price, $reason = 'payment_required', array $more = array() ) {
		$messages = array(
			'payment_required'     => 'Este artículo cuesta $' . Peaje402_Money::fmt( $price ) . ' MXN para agentes compatibles. Paga con Peaje 402 (esquema codi-prepaid sobre HTTP 402).',
			'no_pocket'            => 'No tienes bolsillo en este sitio. Recárgalo con un push CoDi.',
			'insufficient_pocket'  => 'Tu bolsillo en este sitio no alcanza. Recárgalo con un push CoDi.',
			'daily_cap'            => 'Llegaste a tu tope diario. El dueño del agente puede ajustarlo.',
			'over_max_price'       => 'El precio pasa tu tope por artículo (crawler-max-price).',
			'over_max_article'     => 'El precio pasa el tope por artículo de tu cuenta.',
			'bad_key'              => 'La credencial o pase de agente no es válido.',
			'grant_revoked'        => 'El pase de autorización fue revocado.',
			'grant_expired'        => 'El pase de autorización expiró; solicita uno nuevo.',
			'grant_scope_mismatch' => 'El pase no corresponde a este sitio o artículo.',
		);
		$announced = ! empty( $site['public_api_url'] ) ? $site['public_api_url'] : $site['api_url'];
		$api       = rtrim( (string) $announced, '/' );
		$extra     = array_merge(
			array(
				'reason'           => $reason,
				'post_id'          => isset( $post['id'] ) ? (string) $post['id'] : '',
				'title'            => $post['title'],
				'pocket_topup'     => Peaje402_Money::fmt( $site['pocket_topup_cents'] ),
				'request_endpoint' => $api . '/agents/request',
				'grants_endpoint'  => $api . '/agents/grants',
				'signup_endpoint'  => $api . '/agents',
				'human_url'        => $post['url'],
				'client'           => 'Instala desde el repo: pip install -e ./agent && peaje402 init --celular TU_CELULAR --api ' . $api,
			),
			$more
		);
		$body = array(
			'x402Version' => 2,
			'protocol'    => 'peaje402-codi-prepaid',
			'error'       => isset( $messages[ $reason ] ) ? $messages[ $reason ] : $messages['payment_required'],
			'resource'    => array(
				'url'         => $post['url'],
				'description' => $post['summary'],
				'mimeType'    => 'text/markdown',
			),
			'accepts'     => array(
				array(
					'scheme'            => self::SCHEME,
					'network'           => self::NETWORK,
					'amount'            => Peaje402_Money::fmt( $price ),
					'asset'             => 'MXN',
					'payTo'             => $site['site_id'],
					'maxTimeoutSeconds' => 600,
					'extra'             => $extra,
				),
			),
		);
		$json = self::json( $body );
		return array(
			'status'  => 402,
			'headers' => array(
				'Content-Type'     => 'application/json; charset=utf-8',
				'PAYMENT-REQUIRED' => base64_encode( $json ),
				'crawler-price'    => Peaje402_Money::fmt( $price ),
				'Cache-Control'    => 'no-store, no-cache, must-revalidate, private',
				'Pragma'           => 'no-cache',
				'Vary'             => 'Accept, User-Agent, Authorization',
				'X-Robots-Tag'     => 'noindex',
			),
			'body'    => $json,
		);
	}

	public static function json( $data ) {
		return json_encode( $data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES );
	}
}
