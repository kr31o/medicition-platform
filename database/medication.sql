SET NAMES utf8mb4;
CREATE DATABASE IF NOT EXISTS `medication` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE `medication`;

CREATE TABLE `medications` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `brand_name` VARCHAR(150) NOT NULL,
  `generic_name` VARCHAR(150) NOT NULL,
  `strength` VARCHAR(50) NOT NULL,
  `dosage_form` VARCHAR(24) NOT NULL,
  `category` VARCHAR(24) NOT NULL DEFAULT 'OTHER',
  `manufacturer` VARCHAR(120) DEFAULT NULL,
  `pack_size` DECIMAL(10, 2) NOT NULL,
  `pack_unit` VARCHAR(16) NOT NULL,
  `description` VARCHAR(2000) DEFAULT NULL,
  `composition_key` CHAR(40) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `is_active` TINYINT(1) NOT NULL DEFAULT '1',
  `stock_quantity` INT UNSIGNED NOT NULL DEFAULT '5000',
  `low_stock_threshold` INT UNSIGNED NOT NULL DEFAULT '500',
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_medications_identity` (`brand_name`, `strength`, `dosage_form`),
  UNIQUE KEY `uq_medications_public_id` (`public_id`),
  KEY `idx_medications_active_brand` (`is_active`, `brand_name`),
  KEY `idx_medications_active_category` (`is_active`, `category`),
  KEY `idx_medications_active_composition` (`is_active`, `composition_key`),
  KEY `idx_medications_active_generic` (`is_active`, `generic_name`),

  CONSTRAINT `chk_medications_brand_name` CHECK (CHAR_LENGTH(TRIM(`brand_name`)) > 0),
  CONSTRAINT `chk_medications_category` CHECK (
    `category` IN (
      'ANALGESIC', 'ANTIBIOTIC', 'CARDIOVASCULAR', 'DIABETES', 'RESPIRATORY',
      'GASTROINTESTINAL', 'ALLERGY', 'VITAMINS', 'DERMATOLOGY', 'NEUROLOGY', 'HORMONAL',
      'EYE_ENT', 'MUSCULOSKELETAL', 'OTHER'
    )
  ),
  CONSTRAINT `chk_medications_dosage_form` CHECK (
    `dosage_form` IN (
      'TABLET', 'CAPSULE', 'SYRUP', 'SUSPENSION', 'INJECTION', 'CREAM', 'OINTMENT', 'GEL',
      'DROPS', 'INHALER', 'SUPPOSITORY', 'PATCH', 'SACHET', 'OTHER'
    )
  ),
  CONSTRAINT `chk_medications_generic_name` CHECK (CHAR_LENGTH(TRIM(`generic_name`)) > 0),
  CONSTRAINT `chk_medications_pack_size` CHECK (`pack_size` > 0),
  CONSTRAINT `chk_medications_pack_unit` CHECK (
    `pack_unit` IN ('TABLET', 'CAPSULE', 'ML', 'G', 'DOSE', 'PIECE')
  ),
  CONSTRAINT `chk_medications_strength` CHECK (CHAR_LENGTH(TRIM(`strength`)) > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `medication_requests` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `request_type` VARCHAR(16) NOT NULL,
  `requester_user_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `requester_role` VARCHAR(16) NOT NULL,
  `requester_name` VARCHAR(150) NOT NULL,
  `medication_id` BIGINT UNSIGNED DEFAULT NULL,
  `medication_name` VARCHAR(150) DEFAULT NULL,
  `details` VARCHAR(300) DEFAULT NULL,
  `note` VARCHAR(500) DEFAULT NULL,
  `status` VARCHAR(16) NOT NULL DEFAULT 'OPEN',
  `admin_reply` VARCHAR(500) DEFAULT NULL,
  `answered_by_user_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL,
  `answered_at` DATETIME(6) DEFAULT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_medication_requests_public_id` (`public_id`),
  KEY `fk_medication_requests_medication` (`medication_id`),
  KEY `idx_medication_requests_requester` (`requester_user_public_id`, `id`),
  KEY `idx_medication_requests_status` (`status`, `id`),

  CONSTRAINT `fk_medication_requests_medication`
    FOREIGN KEY (`medication_id`) REFERENCES `medications` (`id`)
    ON DELETE RESTRICT,

  CONSTRAINT `chk_medication_requests_answer` CHECK (
    ((`status` = 'OPEN') AND (`answered_at` IS NULL) AND (`answered_by_user_public_id` IS NULL))
    OR (
         (`status` <> 'OPEN')
         AND (`answered_at` IS NOT NULL)
         AND (`answered_by_user_public_id` IS NOT NULL)
       )
  ),
  CONSTRAINT `chk_medication_requests_reject_reason` CHECK (
    (`status` <> 'REJECTED')
    OR ((`admin_reply` IS NOT NULL) AND (CHAR_LENGTH(TRIM(`admin_reply`)) > 0))
  ),
  CONSTRAINT `chk_medication_requests_role` CHECK (`requester_role` IN ('PATIENT', 'PHARMACY')),
  CONSTRAINT `chk_medication_requests_status` CHECK (`status` IN ('OPEN', 'RESOLVED', 'REJECTED')),
  CONSTRAINT `chk_medication_requests_subject` CHECK (
    (
      (`request_type` = 'SHORTAGE')
      AND (`medication_id` IS NOT NULL)
      AND (`medication_name` IS NULL)
    )
    OR (
         (`request_type` = 'NEW_MEDICATION')
         AND (`medication_id` IS NULL)
         AND (`medication_name` IS NOT NULL)
         AND (CHAR_LENGTH(TRIM(`medication_name`)) > 0)
       )
  )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `stock_supplies` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `pharmacy_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `pharmacy_name` VARCHAR(150) NOT NULL,
  `status` VARCHAR(16) NOT NULL DEFAULT 'PENDING',
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `settled_at` DATETIME(6) DEFAULT NULL,

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_stock_supplies_public_id` (`public_id`),
  KEY `idx_stock_supplies_status` (`status`, `created_at`),

  CONSTRAINT `chk_stock_supplies_settled` CHECK ((`status` = 'PENDING') = (`settled_at` IS NULL)),
  CONSTRAINT `chk_stock_supplies_status` CHECK (`status` IN ('PENDING', 'CONFIRMED', 'RETURNED'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `stock_movements` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `medication_id` BIGINT UNSIGNED NOT NULL,
  `movement_type` VARCHAR(16) NOT NULL,
  `quantity_change` INT NOT NULL,
  `quantity_after_change` INT UNSIGNED NOT NULL,
  `supply_id` BIGINT UNSIGNED DEFAULT NULL,
  `note` VARCHAR(255) DEFAULT NULL,
  `actor_user_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL,
  `actor_role` VARCHAR(16) NOT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_stock_movements_public_id` (`public_id`),
  UNIQUE KEY `uq_stock_movements_supply` (`supply_id`, `medication_id`, `movement_type`),
  KEY `idx_stock_movements_medication` (`medication_id`, `id`),

  CONSTRAINT `fk_stock_movements_medication`
    FOREIGN KEY (`medication_id`) REFERENCES `medications` (`id`)
    ON DELETE RESTRICT,
  CONSTRAINT `fk_stock_movements_supply`
    FOREIGN KEY (`supply_id`) REFERENCES `stock_supplies` (`id`)
    ON DELETE RESTRICT,

  CONSTRAINT `chk_stock_movements_delta` CHECK (`quantity_change` <> 0),
  CONSTRAINT `chk_stock_movements_supply_link` CHECK (
    (`movement_type` IN ('SUPPLY', 'SUPPLY_RETURN')) = (`supply_id` IS NOT NULL)
  ),
  CONSTRAINT `chk_stock_movements_type` CHECK (
    `movement_type` IN ('RESTOCK', 'WITHDRAWAL', 'COUNT', 'SUPPLY', 'SUPPLY_RETURN')
  )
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
  UNIQUE KEY `uq_medication_outbox_event_id` (`event_id`),
  KEY `idx_medication_outbox_status_id` (`status`, `id`),

  CONSTRAINT `chk_medication_outbox_event_type` CHECK (CHAR_LENGTH(TRIM(`event_type`)) > 0),
  CONSTRAINT `chk_medication_outbox_failed_error` CHECK (
    (`status` <> 'FAILED')
    OR ((`last_error` IS NOT NULL) AND (CHAR_LENGTH(TRIM(`last_error`)) > 0))
  ),
  CONSTRAINT `chk_medication_outbox_publish_state` CHECK (
    ((`status` = 'PUBLISHED') AND (`published_at` IS NOT NULL))
    OR ((`status` <> 'PUBLISHED') AND (`published_at` IS NULL))
  ),
  CONSTRAINT `chk_medication_outbox_status` CHECK (`status` IN ('PENDING', 'PUBLISHED', 'FAILED')),
  CONSTRAINT `chk_medication_outbox_version` CHECK (`version` >= 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
