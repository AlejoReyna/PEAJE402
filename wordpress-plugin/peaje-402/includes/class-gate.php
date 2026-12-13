<?php
defined( 'ABSPATH' ) || exit;

/**
 * Lo que decide el plugin en cada visita de un agente. No toca WordPress directamente:
 * recibe los encabezados, el artículo ya resuelto y el cliente del backend, y devuelve la respuesta.
 */
class Peaje402_Gate {
	/** @var Peaje402_Detector */
	private $detector;
	/** @var Peaje402_Backend */
	private $backend;
	/** @var array site_id, api_url, public_api_url (opcional), pocket_topup_cents */
	private $site;

	public function __construct( Peaje402_Detector $detector, Peaje402_Backend $backend, array $site ) {
		$this->detector = $detector;
		$this->backend  = $backend;
		$this->site     = $site;
	}

	/**
	 * @param array $headers Encabezados de la petición, en minúsculas.
	 * @param array $post    id, title, url, summary, price_cents, markdown (callable que da el cuerpo completo).
	 * @return array{status:int, headers:array, body:string}|null  null = WordPress sigue normal.
	 */
	public function handle( array $headers, array $post ) {
		if ( empty( $post['price_cents'] ) || ! $this->backend->is_connected() ) {
			return null;
		}
		$who = $this->detector->classify( $headers );
		if ( ! $who['agent'] ) {
			return null;
		}
		$price = (int) $post['price_cents'];

		if ( null !== $who['max_price'] ) {
			$max_cents = Peaje402_Money::to_cents( $who['max_price'] );
			if ( null !== $max_cents && $price > $max_cents ) {
				return Peaje402_X402::payment_required( $post, $this->site, $price, 'over_max_price' );
			}
		}
		if ( ! $who['key'] ) {
			return Peaje402_X402::payment_required( $post, $this->site, $price );
		}

		$res = $this->backend->charge( $who['key'], $post['id'], $price, $who['max_price'], $post['title'] );
		if ( 200 !== $res['status'] ) {
			$code = 0 === $res['status'] ? 503 : 502;
			return array(
				'status'  => $code,
				'headers' => array(
					'Content-Type'  => 'application/json; charset=utf-8',
					'Retry-After'   => '5',
					'Cache-Control' => 'no-store, no-cache, must-revalidate, private',
					'Pragma'        => 'no-cache',
					'Vary'          => 'Accept, User-Agent, Authorization',
				),
				'body'    => Peaje402_X402::json( array( 'error' => 'payment_backend_unavailable' ) ),
			);
		}
		$data = $res['data'];
		if ( empty( $data['ok'] ) ) {
			$reason = isset( $data['reason'] ) ? (string) $data['reason'] : 'payment_required';
			$more   = isset( $data['balance'] ) ? array( 'balance' => (string) $data['balance'] ) : array();
			if ( isset( $data['pocket_topup'] ) ) {
				$more['pocket_topup'] = (string) $data['pocket_topup'];
			}
			if ( 'no_key' === $reason ) {
				$reason = 'bad_key';
			}
			return Peaje402_X402::payment_required( $post, $this->site, $price, $reason, $more );
		}
		return $this->deliver(
			$who['format'],
			$post,
			(string) $data['charged'],
			isset( $data['balance'] ) ? (string) $data['balance'] : '',
			! empty( $data['already_paid'] )
		);
	}

	private function deliver( $format, array $post, $charged, $balance, $already_paid = false ) {
		$markdown = call_user_func( $post['markdown'] );
		$headers  = array(
			'crawler-charged' => $charged,
			'X-Peaje-Balance' => $balance,
			'X-Peaje-Site'    => (string) $this->site['site_id'],
			'X-Peaje-Post'    => (string) $post['id'],
			'X-Peaje-Reread'  => $already_paid ? '1' : '0',
			'Cache-Control'   => 'no-store, no-cache, must-revalidate, private',
			'Pragma'          => 'no-cache',
			'Vary'            => 'Accept, User-Agent, Authorization',
			'X-Robots-Tag'    => 'noindex',
		);
		if ( 'json' === $format ) {
			$headers['Content-Type'] = 'application/json; charset=utf-8';
			$body = Peaje402_X402::json(
				array(
					'title'        => $post['title'],
					'url'          => $post['url'],
					'post_id'      => (string) $post['id'],
					'markdown'     => $markdown,
					'charged'      => $charged,
					'currency'     => 'MXN',
					'balance'      => $balance,
					'already_paid' => $already_paid,
				)
			);
		} else {
			$headers['Content-Type'] = 'text/markdown; charset=utf-8';
			$body = '# ' . $post['title'] . "\n\n<" . $post['url'] . ">\n\n" . $markdown;
		}
		return array( 'status' => 200, 'headers' => $headers, 'body' => $body );
	}
}
