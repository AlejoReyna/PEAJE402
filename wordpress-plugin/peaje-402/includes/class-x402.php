<?php
defined( 'ABSPATH' ) || exit;

/**
 * Arma la respuesta 402 en formato x402 v2 con un esquema propio, "codi-prepaid",
 * más los encabezados crawler-* que usa Cloudflare en pay per crawl.
 */
class Peaje402_X402 {
	const SCHEME  = 'codi-prepaid';
	const NETWORK = 'codi:mx';

	/**
	 * @param array $post     id, title, url, summary.
	 * @param array $site     site_id, api_url, pocket_topup_cents.
	 * @param int   $price    centavos.
	 * @param string $reason  payment_required | no_pocket | insufficient_pocket | daily_cap | over_max_price | over_max_article.
	 * @return array{status:int, headers:array, body:string}
	 */
	public static function payment_required( array $post, array $site, $price, $reason = 'payment_required', array $more = array() ) {
		$messages = array(
			'payment_required'    => 'Este artículo cuesta $' . Peaje402_Money::fmt( $price ) . ' MXN para agentes. Paga con Peaje 402 (CoDi).',
			'no_pocket'           => 'No tienes bolsillo en este sitio. Recárgalo con un push CoDi.',
			'insufficient_pocket' => 'Tu bolsillo en este sitio no alcanza. Recárgalo con un push CoDi.',
			'daily_cap'           => 'Llegaste a tu tope diario. El dueño del agente puede subirlo.',
			'over_max_price'      => 'El precio pasa tu tope por artículo (crawler-max-price).',
			'over_max_article'    => 'El precio pasa el tope por artículo de tu cuenta.',
			'bad_key'             => 'La llave de agente no es válida.',
		);
		$api   = rtrim( $site['api_url'], '/' );
		$extra = array_merge( array(
			'reason'           => $reason,
			'title'            => $post['title'],
			'pocket_topup'     => Peaje402_Money::fmt( $site['pocket_topup_cents'] ),
			'request_endpoint' => $api . '/agents/request',
			'signup_endpoint'  => $api . '/agents',
			'human_url'        => $post['url'] . '#peaje402',
			'client'           => 'pip install peaje402 && peaje402 init --celular TU_CELULAR',
		), $more );
		$body = array(
			'x402Version' => 2,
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
				'Cache-Control'    => 'no-store, private',
				'Vary'             => 'Accept, User-Agent, Authorization',
			),
			'body'    => $json,
		);
	}

	public static function json( $data ) {
		return json_encode( $data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES );
	}
}
