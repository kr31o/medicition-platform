SET NAMES utf8mb4;
CREATE DATABASE IF NOT EXISTS `orders` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE `orders`;

CREATE TABLE `orders` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `kind` VARCHAR(16) NOT NULL,
  `patient_user_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `patient_name_snapshot` VARCHAR(120) NOT NULL,
  `pharmacy_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `pharmacy_owner_user_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `pharmacy_name_snapshot` VARCHAR(150) NOT NULL,
  `status` VARCHAR(16) NOT NULL,
  `status_reason` VARCHAR(500) DEFAULT NULL,
  `total_amount` DECIMAL(12, 2) NOT NULL,
  `currency` CHAR(3) CHARACTER SET ascii COLLATE ascii_general_ci NOT NULL,
  `patient_note` VARCHAR(500) DEFAULT NULL,
  `idempotency_key` VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `request_hash` CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `dispense_attempt_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL,
  `dispense_attempt_at` DATETIME(6) DEFAULT NULL,
  `deduction_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL,
  `dispensed_at` DATETIME(6) DEFAULT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_orders_public_id` (`public_id`),
  UNIQUE KEY `uq_orders_patient_idempotency` (`patient_user_public_id`, `idempotency_key`),
  UNIQUE KEY `uq_orders_deduction_ref` (`deduction_id`),
  KEY `idx_orders_pharmacy_status` (`pharmacy_public_id`, `status`, `created_at`),
  KEY `idx_orders_dispense_attempt` (`dispense_attempt_id`),
  KEY `idx_orders_patient_created` (`patient_user_public_id`, `created_at`),

  CONSTRAINT `chk_orders_dispense_attempt` CHECK (
    (`dispense_attempt_id` IS NULL) = (`dispense_attempt_at` IS NULL)
  ),
  CONSTRAINT `chk_orders_dispensed_state` CHECK (
    (`status` = 'DISPENSED') = ((`deduction_id` IS NOT NULL) AND (`dispensed_at` IS NOT NULL))
  ),
  CONSTRAINT `chk_orders_kind` CHECK (`kind` IN ('STANDARD', 'PRESCRIPTION')),
  CONSTRAINT `chk_orders_prescription_states` CHECK (
    (`kind` = 'PRESCRIPTION') OR (`status` NOT IN ('IN_REVIEW', 'QUOTED'))
  ),
  CONSTRAINT `chk_orders_rejection_reason` CHECK (
    (`status` <> 'REJECTED')
    OR ((`status_reason` IS NOT NULL) AND (CHAR_LENGTH(TRIM(`status_reason`)) > 0))
  ),
  CONSTRAINT `chk_orders_status` CHECK (
    `status` IN ('IN_REVIEW', 'QUOTED', 'PENDING', 'DISPENSED', 'REJECTED', 'CANCELLED')
  ),
  CONSTRAINT `chk_orders_total` CHECK (`total_amount` >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `order_items` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `order_id` BIGINT UNSIGNED NOT NULL,
  `medication_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `brand_name` VARCHAR(150) NOT NULL,
  `generic_name` VARCHAR(150) NOT NULL,
  `strength` VARCHAR(50) NOT NULL,
  `dosage_form` VARCHAR(24) NOT NULL,
  `pack_size` DECIMAL(10, 2) NOT NULL,
  `pack_unit` VARCHAR(16) NOT NULL,
  `quantity` INT NOT NULL,
  `unit_price_snapshot` DECIMAL(10, 2) NOT NULL,
  `line_total` DECIMAL(12, 2) NOT NULL,
  `dose_plan` JSON DEFAULT NULL,

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_order_items_public_id` (`public_id`),
  UNIQUE KEY `uq_order_items_order_medication` (`order_id`, `medication_public_id`),

  CONSTRAINT `fk_order_items_order`
    FOREIGN KEY (`order_id`) REFERENCES `orders` (`id`)
    ON DELETE RESTRICT,

  CONSTRAINT `chk_order_items_line_total` CHECK (
    `line_total` = (`quantity` * `unit_price_snapshot`)
  ),
  CONSTRAINT `chk_order_items_pack_size` CHECK (`pack_size` > 0),
  CONSTRAINT `chk_order_items_quantity` CHECK (`quantity` > 0),
  CONSTRAINT `chk_order_items_unit_price` CHECK (`unit_price_snapshot` >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `order_prescriptions` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `order_id` BIGINT UNSIGNED NOT NULL,
  `original_filename` VARCHAR(200) NOT NULL,
  `content_type` VARCHAR(64) NOT NULL,
  `size_bytes` INT UNSIGNED NOT NULL,
  `sha256` CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `storage_key` VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_order_prescriptions_order` (`order_id`),
  UNIQUE KEY `uq_order_prescriptions_storage_key` (`storage_key`),

  CONSTRAINT `fk_order_prescriptions_order`
    FOREIGN KEY (`order_id`) REFERENCES `orders` (`id`)
    ON DELETE RESTRICT,

  CONSTRAINT `chk_order_prescriptions_size` CHECK (`size_bytes` > 0),
  CONSTRAINT `chk_order_prescriptions_type` CHECK (
    `content_type` IN ('image/jpeg', 'image/png', 'application/pdf')
  )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `order_missing_items` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `order_id` BIGINT UNSIGNED NOT NULL,
  `name` VARCHAR(150) NOT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  KEY `idx_order_missing_items_order` (`order_id`, `id`),

  CONSTRAINT `fk_order_missing_items_order`
    FOREIGN KEY (`order_id`) REFERENCES `orders` (`id`)
    ON DELETE RESTRICT,

  CONSTRAINT `chk_order_missing_items_name` CHECK (CHAR_LENGTH(TRIM(`name`)) > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `order_status_history` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `order_id` BIGINT UNSIGNED NOT NULL,
  `from_status` VARCHAR(16) DEFAULT NULL,
  `to_status` VARCHAR(16) NOT NULL,
  `reason` VARCHAR(500) DEFAULT NULL,
  `actor_user_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL,
  `actor_role` VARCHAR(16) NOT NULL,
  `changed_at` DATETIME(6) NOT NULL,

  PRIMARY KEY (`id`),
  KEY `idx_order_status_history_order` (`order_id`, `id`),

  CONSTRAINT `fk_order_status_history_order`
    FOREIGN KEY (`order_id`) REFERENCES `orders` (`id`)
    ON DELETE RESTRICT,

  CONSTRAINT `chk_order_status_history_actor` CHECK (
    `actor_role` IN ('PATIENT', 'PHARMACY', 'ADMIN', 'SYSTEM')
  ),
  CONSTRAINT `chk_order_status_history_from` CHECK (
    (`from_status` IS NULL)
    OR (
         `from_status` IN (
           'IN_REVIEW', 'QUOTED', 'PENDING', 'DISPENSED', 'REJECTED', 'CANCELLED'
         )
       )
  ),
  CONSTRAINT `chk_order_status_history_reason` CHECK (
    (`to_status` <> 'REJECTED')
    OR ((`reason` IS NOT NULL) AND (CHAR_LENGTH(TRIM(`reason`)) > 0))
  ),
  CONSTRAINT `chk_order_status_history_to` CHECK (
    `to_status` IN ('IN_REVIEW', 'QUOTED', 'PENDING', 'DISPENSED', 'REJECTED', 'CANCELLED')
  )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `conversations` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `patient_user_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `patient_name_snapshot` VARCHAR(120) NOT NULL,
  `pharmacy_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `pharmacy_owner_user_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `pharmacy_name_snapshot` VARCHAR(150) NOT NULL,
  `order_id` BIGINT UNSIGNED DEFAULT NULL,
  `thread_key` BIGINT UNSIGNED
    GENERATED ALWAYS AS (COALESCE(`order_id`, 0)) STORED NOT NULL,
  `last_message_at` DATETIME(6) DEFAULT NULL,
  `patient_last_read_id` BIGINT UNSIGNED DEFAULT NULL,
  `pharmacy_last_read_id` BIGINT UNSIGNED DEFAULT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_conversations_public_id` (`public_id`),
  UNIQUE KEY `uq_conversations_thread` (`patient_user_public_id`, `pharmacy_public_id`, `thread_key`),
  KEY `idx_conversations_patient_recent` (`patient_user_public_id`, `last_message_at`),
  KEY `idx_conversations_pharmacy_recent` (`pharmacy_public_id`, `last_message_at`),
  KEY `idx_conversations_order` (`order_id`),

  CONSTRAINT `fk_conversations_order`
    FOREIGN KEY (`order_id`) REFERENCES `orders` (`id`)
    ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `messages` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `conversation_id` BIGINT UNSIGNED NOT NULL,
  `sender_role` VARCHAR(16) NOT NULL,
  `sender_user_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `body` VARCHAR(1000) NOT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_messages_public_id` (`public_id`),
  KEY `idx_messages_conversation` (`conversation_id`, `id`),

  CONSTRAINT `fk_messages_conversation`
    FOREIGN KEY (`conversation_id`) REFERENCES `conversations` (`id`)
    ON DELETE RESTRICT,

  CONSTRAINT `chk_messages_body` CHECK (CHAR_LENGTH(TRIM(`body`)) > 0),
  CONSTRAINT `chk_messages_sender_role` CHECK (`sender_role` IN ('PATIENT', 'PHARMACY'))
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
  UNIQUE KEY `uq_order_outbox_event_id` (`event_id`),
  KEY `idx_order_outbox_status_id` (`status`, `id`),

  CONSTRAINT `chk_order_outbox_event_type` CHECK (CHAR_LENGTH(TRIM(`event_type`)) > 0),
  CONSTRAINT `chk_order_outbox_failed_error` CHECK (
    (`status` <> 'FAILED')
    OR ((`last_error` IS NOT NULL) AND (CHAR_LENGTH(TRIM(`last_error`)) > 0))
  ),
  CONSTRAINT `chk_order_outbox_publish_state` CHECK (
    ((`status` = 'PUBLISHED') AND (`published_at` IS NOT NULL))
    OR ((`status` <> 'PUBLISHED') AND (`published_at` IS NULL))
  ),
  CONSTRAINT `chk_order_outbox_status` CHECK (`status` IN ('PENDING', 'PUBLISHED', 'FAILED')),
  CONSTRAINT `chk_order_outbox_version` CHECK (`version` >= 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
