SET NAMES utf8mb4;
CREATE DATABASE IF NOT EXISTS `auth` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE `auth`;

CREATE TABLE `auth_rate_limits` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `scope` VARCHAR(64) NOT NULL,
  `key_hash` CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `window_started_at` DATETIME(6) NOT NULL,
  `request_count` INT UNSIGNED NOT NULL DEFAULT '0',
  `request_limit` INT UNSIGNED NOT NULL,
  `window_seconds` INT UNSIGNED NOT NULL,
  `expires_at` DATETIME(6) NOT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_auth_rate_limits_scope_key` (`scope`, `key_hash`),

  CONSTRAINT `chk_auth_rate_limits_limit` CHECK (`request_limit` >= 1),
  CONSTRAINT `chk_auth_rate_limits_scope_nonempty` CHECK (CHAR_LENGTH(TRIM(`scope`)) > 0),
  CONSTRAINT `chk_auth_rate_limits_window` CHECK (`window_seconds` >= 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `users` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `email` VARCHAR(320) DEFAULT NULL,
  `phone` VARCHAR(32) DEFAULT NULL,
  `password_hash` VARCHAR(255) NOT NULL,
  `role` VARCHAR(20) NOT NULL,
  `status` VARCHAR(24) NOT NULL DEFAULT 'ACTIVE',
  `status_reason` VARCHAR(500) DEFAULT NULL,
  `status_changed_at` DATETIME(6) DEFAULT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_users_public_id` (`public_id`),
  UNIQUE KEY `uq_users_email` (`email`),
  UNIQUE KEY `uq_users_phone` (`phone`),

  CONSTRAINT `chk_users_email_nonempty` CHECK (
    (`email` IS NULL) OR (CHAR_LENGTH(TRIM(`email`)) > 0)
  ),
  CONSTRAINT `chk_users_identity` CHECK ((`email` IS NOT NULL) OR (`phone` IS NOT NULL)),
  CONSTRAINT `chk_users_phone_nonempty` CHECK (
    (`phone` IS NULL) OR (CHAR_LENGTH(TRIM(`phone`)) > 0)
  ),
  CONSTRAINT `chk_users_role` CHECK (`role` IN ('PATIENT', 'PHARMACY', 'ADMIN')),
  CONSTRAINT `chk_users_status` CHECK (`status` IN ('ACTIVE', 'SUSPENDED', 'DEACTIVATED')),
  CONSTRAINT `chk_users_status_reason` CHECK (
    (`status` <> 'SUSPENDED')
    OR ((`status_reason` IS NOT NULL) AND (CHAR_LENGTH(TRIM(`status_reason`)) > 0))
  )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `refresh_sessions` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `family_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `user_id` BIGINT UNSIGNED NOT NULL,
  `token_hash` CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `expires_at` DATETIME(6) NOT NULL,
  `revoked_at` DATETIME(6) DEFAULT NULL,
  `replaced_by_id` BIGINT UNSIGNED DEFAULT NULL,
  `revoked_reason` VARCHAR(128) DEFAULT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `last_used_at` DATETIME(6) DEFAULT NULL,

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_refresh_sessions_public_id` (`public_id`),
  UNIQUE KEY `uq_refresh_sessions_token_hash` (`token_hash`),
  KEY `fk_refresh_sessions_replaced_by` (`replaced_by_id`),
  KEY `idx_refresh_sessions_family_id` (`family_id`),
  KEY `idx_refresh_sessions_user_id` (`user_id`),

  CONSTRAINT `fk_refresh_sessions_replaced_by`
    FOREIGN KEY (`replaced_by_id`) REFERENCES `refresh_sessions` (`id`)
    ON DELETE SET NULL ON UPDATE RESTRICT,
  CONSTRAINT `fk_refresh_sessions_user`
    FOREIGN KEY (`user_id`) REFERENCES `users` (`id`)
    ON DELETE CASCADE ON UPDATE RESTRICT,

  CONSTRAINT `chk_refresh_sessions_expiry` CHECK (`expires_at` > `created_at`),
  CONSTRAINT `chk_refresh_sessions_last_used` CHECK (
    (`last_used_at` IS NULL)
    OR ((`last_used_at` >= `created_at`) AND (`last_used_at` <= `expires_at`))
  ),
  CONSTRAINT `chk_refresh_sessions_public_ids` CHECK (
    (CHAR_LENGTH(`public_id`) = 36) AND (CHAR_LENGTH(`family_id`) = 36)
  ),
  CONSTRAINT `chk_refresh_sessions_revoked` CHECK (
    (`revoked_at` IS NULL) OR (`revoked_at` >= `created_at`)
  ),
  CONSTRAINT `chk_refresh_sessions_revoked_reason` CHECK (
    ((`revoked_at` IS NULL) AND (`revoked_reason` IS NULL))
    OR (
         (`revoked_at` IS NOT NULL)
         AND (`revoked_reason` IS NOT NULL)
         AND (CHAR_LENGTH(TRIM(`revoked_reason`)) > 0)
       )
  )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `patients` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `user_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `full_name` VARCHAR(120) NOT NULL,
  `date_of_birth` DATE DEFAULT NULL,
  `gender` VARCHAR(8) DEFAULT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_patients_public_id` (`public_id`),
  UNIQUE KEY `uq_patients_user_ref` (`user_public_id`),

  CONSTRAINT `chk_patients_date_of_birth` CHECK (
    (`date_of_birth` IS NULL) OR (`date_of_birth` >= '1900-01-01')
  ),
  CONSTRAINT `chk_patients_full_name` CHECK (CHAR_LENGTH(TRIM(`full_name`)) > 0),
  CONSTRAINT `chk_patients_gender` CHECK ((`gender` IS NULL) OR (`gender` IN ('MALE', 'FEMALE')))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `outbox_events` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `event_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `aggregate_type` VARCHAR(64) NOT NULL,
  `aggregate_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `event_type` VARCHAR(128) NOT NULL,
  `version` INT UNSIGNED NOT NULL DEFAULT '1',
  `correlation_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL,
  `causation_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL,
  `payload` JSON NOT NULL,
  `status` VARCHAR(16) NOT NULL DEFAULT 'PENDING',
  `attempts` INT UNSIGNED NOT NULL DEFAULT '0',
  `last_error` TEXT,
  `occurred_at` DATETIME(6) NOT NULL,
  `published_at` DATETIME(6) DEFAULT NULL,

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_auth_outbox_event_id` (`event_id`),
  KEY `idx_auth_outbox_status_occurred` (`status`, `occurred_at`),

  CONSTRAINT `chk_auth_outbox_aggregate_id_format` CHECK (CHAR_LENGTH(TRIM(`aggregate_id`)) = 36),
  CONSTRAINT `chk_auth_outbox_aggregate_type_nonempty` CHECK (
    CHAR_LENGTH(TRIM(`aggregate_type`)) > 0
  ),
  CONSTRAINT `chk_auth_outbox_causation_id_format` CHECK (
    (`causation_id` IS NULL) OR (CHAR_LENGTH(TRIM(`causation_id`)) = 36)
  ),
  CONSTRAINT `chk_auth_outbox_correlation_id_format` CHECK (
    (`correlation_id` IS NULL) OR (CHAR_LENGTH(TRIM(`correlation_id`)) = 36)
  ),
  CONSTRAINT `chk_auth_outbox_event_id_format` CHECK (CHAR_LENGTH(TRIM(`event_id`)) = 36),
  CONSTRAINT `chk_auth_outbox_event_type` CHECK (CHAR_LENGTH(TRIM(`event_type`)) > 0),
  CONSTRAINT `chk_auth_outbox_failed_error` CHECK (
    (`status` <> 'FAILED')
    OR ((`last_error` IS NOT NULL) AND (CHAR_LENGTH(TRIM(`last_error`)) > 0))
  ),
  CONSTRAINT `chk_auth_outbox_publish_state` CHECK (
    ((`status` = 'PUBLISHED') AND (`published_at` IS NOT NULL))
    OR ((`status` <> 'PUBLISHED') AND (`published_at` IS NULL))
  ),
  CONSTRAINT `chk_auth_outbox_status` CHECK (`status` IN ('PENDING', 'PUBLISHED', 'FAILED')),
  CONSTRAINT `chk_auth_outbox_version` CHECK (`version` >= 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
