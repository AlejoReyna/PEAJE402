<?php
defined( 'WP_UNINSTALL_PLUGIN' ) || exit;
delete_option( 'peaje402_settings' );
delete_option( 'peaje402_site_secret' );
delete_post_meta_by_key( '_peaje402_price' );
