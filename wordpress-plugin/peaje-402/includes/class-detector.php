<?php
/**
 * Decide si una visita viene de un agente de IA compatible y qué formato pide.
 *
 * La clasificación por cabeceras es heurística: está pensada para agentes cooperativos
 * que solicitan contenido estructurado (Markdown/JSON) y respetan la política del editor.
 */
defined( 'ABSPATH' ) || exit;

class Peaje402_Detector {

	const DEFAULT_AGENTS = array(
		'GPTBot', 'ChatGPT-User', 'OAI-SearchBot', 'ClaudeBot', 'Claude-User', 'Claude-SearchBot', 'anthropic-ai',
		'PerplexityBot', 'Perplexity-User', 'Google-Extended', 'CCBot', 'Bytespider', 'Amazonbot',
		'meta-externalagent', 'cohere-ai', 'DuckAssistBot', 'MistralAI-User', 'Peaje402-Agent',
	);

	const DEFAULT_FREE = array( 'Googlebot', 'Bingbot', 'DuckDuckBot', 'Applebot', 'YandexBot' );

	/** @var string[] */
	private $agents;
	/** @var string[] */
	private $free;

	public function __construct( array $agents = array(), array $free = array() ) {
		$this->agents = $agents ? $agents : self::DEFAULT_AGENTS;
		$this->free   = $free ? $free : self::DEFAULT_FREE;
	}

	/**
	 * @param array $headers Encabezados con nombre en minúsculas.
	 * @return array{agent:bool, free_bot:bool, key:?string, max_price:?string, format:string, reason:string}
	 */
	public function classify( array $headers ) {
		$ua     = isset( $headers['user-agent'] ) ? (string) $headers['user-agent'] : '';
		$accept = isset( $headers['accept'] ) ? strtolower( (string) $headers['accept'] ) : '';
		$auth   = '';
		if ( ! empty( $headers['authorization'] ) ) {
			$auth = trim( (string) $headers['authorization'] );
		} elseif ( ! empty( $headers['x-peaje-authorization'] ) ) {
			$auth = trim( (string) $headers['x-peaje-authorization'] );
		}

		$key = null;
		if ( preg_match( '/^Bearer\s+((?:pk_grant_|pk_agent_)[A-Za-z0-9_-]{16,128})$/', $auth, $m ) ) {
			$key = $m[1];
		}
		$max_price = null;
		if ( isset( $headers['crawler-max-price'] ) && preg_match( '/^\d{1,7}(\.\d{1,2})?$/', trim( $headers['crawler-max-price'] ) ) ) {
			$max_price = trim( $headers['crawler-max-price'] );
		}

		$format = 'html';
		if ( false !== strpos( $accept, 'application/json' ) ) {
			$format = 'json';
		} elseif ( false !== strpos( $accept, 'text/markdown' ) ) {
			$format = 'markdown';
		}

		$result = array(
			'agent'     => false,
			'free_bot'  => false,
			'key'       => $key,
			'max_price' => $max_price,
			'format'    => $format,
			'reason'    => '',
		);

		// Un pase/llave de agente o un tope de precio indican un cliente compatible de Peaje 402.
		if ( $key ) {
			return array_merge( $result, array( 'agent' => true, 'reason' => 'key' ) );
		}
		if ( null !== $max_price ) {
			return array_merge( $result, array( 'agent' => true, 'reason' => 'max_price' ) );
		}
		if ( self::matches( $ua, $this->free ) ) {
			return array_merge( $result, array( 'free_bot' => true, 'reason' => 'free_bot' ) );
		}
		if ( self::matches( $ua, $this->agents ) ) {
			return array_merge( $result, array( 'agent' => true, 'reason' => 'user_agent' ) );
		}
		if ( 'html' !== $format ) {
			return array_merge( $result, array( 'agent' => true, 'reason' => 'accept' ) );
		}
		return $result;
	}

	private static function matches( $ua, array $list ) {
		foreach ( $list as $token ) {
			$token = trim( $token );
			if ( '' !== $token && false !== stripos( $ua, $token ) ) {
				return true;
			}
		}
		return false;
	}

	/** Convierte texto de un textarea (uno por línea) en lista. */
	public static function parse_list( $text ) {
		$items = preg_split( '/[\r\n,]+/', (string) $text );
		return array_values( array_filter( array_map( 'trim', $items ), 'strlen' ) );
	}
}
