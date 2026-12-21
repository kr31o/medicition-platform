SET NAMES utf8mb4;
CREATE DATABASE IF NOT EXISTS `pharmacy` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE `pharmacy`;

CREATE TABLE `pharmacies` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `owner_user_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `name` VARCHAR(150) NOT NULL,
  `license_number` VARCHAR(64) NOT NULL,
  `phone` VARCHAR(16) NOT NULL,
  `city` VARCHAR(100) NOT NULL,
  `address_line` VARCHAR(255) NOT NULL,
  `latitude` DECIMAL(9, 6) NOT NULL,
  `longitude` DECIMAL(9, 6) NOT NULL,
  `opens_at` TIME DEFAULT NULL,
  `closes_at` TIME DEFAULT NULL,
  `open_24h` TINYINT(1) NOT NULL DEFAULT '0',
  `closed_days` TINYINT UNSIGNED NOT NULL DEFAULT '0',
  `status` VARCHAR(24) NOT NULL DEFAULT 'PENDING_APPROVAL',
  `status_reason` VARCHAR(500) DEFAULT NULL,
  `status_changed_at` DATETIME(6) NOT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  `license_key` VARCHAR(64)
    GENERATED ALWAYS AS (IF((`status` = 'REJECTED'), NULL, `license_number`)) STORED,

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_pharmacies_owner_user_ref` (`owner_user_public_id`),
  UNIQUE KEY `uq_pharmacies_public_id` (`public_id`),
  UNIQUE KEY `uq_pharmacies_license_key` (`license_key`),
  KEY `idx_pharmacies_status_created` (`status`, `created_at`),
  KEY `idx_pharmacies_status_location` (`status`, `latitude`, `longitude`),

  CONSTRAINT `chk_pharmacies_closed_days` CHECK (`closed_days` < 127),
  CONSTRAINT `chk_pharmacies_hours` CHECK (
    ((`open_24h` = 1) AND (`opens_at` IS NULL) AND (`closes_at` IS NULL))
    OR (
         (`open_24h` = 0)
         AND (
               ((`opens_at` IS NULL) AND (`closes_at` IS NULL))
               OR (
                    (`opens_at` IS NOT NULL)
                    AND (`closes_at` IS NOT NULL)
                    AND (`opens_at` <> `closes_at`)
                  )
             )
       )
  ),
  CONSTRAINT `chk_pharmacies_latitude` CHECK (`latitude` BETWEEN -(90) AND 90),
  CONSTRAINT `chk_pharmacies_license_number` CHECK (CHAR_LENGTH(TRIM(`license_number`)) > 0),
  CONSTRAINT `chk_pharmacies_longitude` CHECK (`longitude` BETWEEN -(180) AND 180),
  CONSTRAINT `chk_pharmacies_name` CHECK (CHAR_LENGTH(TRIM(`name`)) > 0),
  CONSTRAINT `chk_pharmacies_status` CHECK (
    `status` IN ('PENDING_APPROVAL', 'ACTIVE', 'REJECTED', 'SUSPENDED')
  ),
  CONSTRAINT `chk_pharmacies_status_reason` CHECK (
    (`status` NOT IN ('REJECTED', 'SUSPENDED'))
    OR ((`status_reason` IS NOT NULL) AND (CHAR_LENGTH(TRIM(`status_reason`)) > 0))
  )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `pharmacists` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `pharmacy_id` BIGINT UNSIGNED NOT NULL,
  `full_name` VARCHAR(120) NOT NULL,
  `license_number` VARCHAR(64) NOT NULL,
  `phone` VARCHAR(16) DEFAULT NULL,
  `is_active` TINYINT(1) NOT NULL DEFAULT '1',
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_pharmacists_pharmacy_license` (`pharmacy_id`, `license_number`),
  UNIQUE KEY `uq_pharmacists_public_id` (`public_id`),

  CONSTRAINT `fk_pharmacists_pharmacy`
    FOREIGN KEY (`pharmacy_id`) REFERENCES `pharmacies` (`id`)
    ON DELETE RESTRICT,

  CONSTRAINT `chk_pharmacists_full_name` CHECK (CHAR_LENGTH(TRIM(`full_name`)) > 0),
  CONSTRAINT `chk_pharmacists_license_number` CHECK (CHAR_LENGTH(TRIM(`license_number`)) > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `pharmacy_documents` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `pharmacy_id` BIGINT UNSIGNED NOT NULL,
  `document_type` VARCHAR(32) NOT NULL,
  `original_filename` VARCHAR(255) NOT NULL,
  `content_type` VARCHAR(64) NOT NULL,
  `size_bytes` INT UNSIGNED NOT NULL,
  `sha256` CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `storage_key` VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `uploaded_by_user_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_pharmacy_documents_public_id` (`public_id`),
  UNIQUE KEY `uq_pharmacy_documents_storage_key` (`storage_key`),
  KEY `idx_pharmacy_documents_pharmacy` (`pharmacy_id`, `created_at`),

  CONSTRAINT `fk_pharmacy_documents_pharmacy`
    FOREIGN KEY (`pharmacy_id`) REFERENCES `pharmacies` (`id`)
    ON DELETE RESTRICT,

  CONSTRAINT `chk_pharmacy_documents_content_type` CHECK (
    `content_type` IN ('application/pdf', 'image/png', 'image/jpeg')
  ),
  CONSTRAINT `chk_pharmacy_documents_size` CHECK (`size_bytes` > 0),
  CONSTRAINT `chk_pharmacy_documents_type` CHECK (
    `document_type` IN (
      'PHARMACY_LICENSE', 'COMMERCIAL_REGISTRATION', 'PHARMACIST_LICENSE', 'OTHER'
    )
  )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `pharmacy_status_history` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `pharmacy_id` BIGINT UNSIGNED NOT NULL,
  `from_status` VARCHAR(24) DEFAULT NULL,
  `to_status` VARCHAR(24) NOT NULL,
  `reason` VARCHAR(500) DEFAULT NULL,
  `actor_user_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL,
  `actor_role` VARCHAR(16) NOT NULL,
  `changed_at` DATETIME(6) NOT NULL,

  PRIMARY KEY (`id`),
  KEY `idx_pharmacy_status_history_pharmacy` (`pharmacy_id`, `id`),

  CONSTRAINT `fk_pharmacy_status_history_pharmacy`
    FOREIGN KEY (`pharmacy_id`) REFERENCES `pharmacies` (`id`)
    ON DELETE RESTRICT,

  CONSTRAINT `chk_pharmacy_status_history_actor` CHECK (
    `actor_role` IN ('PHARMACY', 'ADMIN', 'SYSTEM')
  ),
  CONSTRAINT `chk_pharmacy_status_history_from` CHECK (
    (`from_status` IS NULL)
    OR (`from_status` IN ('PENDING_APPROVAL', 'ACTIVE', 'REJECTED', 'SUSPENDED'))
  ),
  CONSTRAINT `chk_pharmacy_status_history_reason` CHECK (
    (`to_status` NOT IN ('REJECTED', 'SUSPENDED'))
    OR ((`reason` IS NOT NULL) AND (CHAR_LENGTH(TRIM(`reason`)) > 0))
  ),
  CONSTRAINT `chk_pharmacy_status_history_to` CHECK (
    `to_status` IN ('PENDING_APPROVAL', 'ACTIVE', 'REJECTED', 'SUSPENDED')
  )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `pharmacy_inventory` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `pharmacy_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `medication_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `quantity` INT NOT NULL DEFAULT '0',
  `unit_price` DECIMAL(10, 2) NOT NULL,
  `is_available` TINYINT(1) NOT NULL DEFAULT '1',
  `low_stock_threshold` INT NOT NULL DEFAULT '5',
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_pharmacy_inventory_item` (`pharmacy_public_id`, `medication_public_id`),
  UNIQUE KEY `uq_pharmacy_inventory_public_id` (`public_id`),
  KEY `idx_pharmacy_inventory_medication` (`medication_public_id`, `is_available`, `quantity`),

  CONSTRAINT `chk_pharmacy_inventory_quantity` CHECK (`quantity` >= 0),
  CONSTRAINT `chk_pharmacy_inventory_threshold` CHECK (`low_stock_threshold` >= 0),
  CONSTRAINT `chk_pharmacy_inventory_unit_price` CHECK (`unit_price` >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `stock_movements` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `inventory_id` BIGINT UNSIGNED NOT NULL,
  `movement_type` VARCHAR(24) NOT NULL,
  `quantity_change` INT NOT NULL,
  `quantity_after_change` INT NOT NULL,
  `reason` VARCHAR(255) DEFAULT NULL,
  `movement_reference_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL,
  `order_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL,
  `actor_user_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL,
  `actor_role` VARCHAR(16) NOT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_stock_movements_public_id` (`public_id`),
  UNIQUE KEY `uq_stock_movements_reference` (`inventory_id`, `movement_type`, `movement_reference_id`),
  KEY `idx_stock_movements_inventory` (`inventory_id`, `id`),
  KEY `idx_stock_movements_reference` (`movement_reference_id`),
  KEY `idx_stock_movements_type_created` (`movement_type`, `created_at`),

  CONSTRAINT `fk_stock_movements_inventory`
    FOREIGN KEY (`inventory_id`) REFERENCES `pharmacy_inventory` (`id`)
    ON DELETE RESTRICT,

  CONSTRAINT `chk_stock_movements_actor` CHECK (`actor_role` IN ('PHARMACY', 'ADMIN', 'SYSTEM')),
  CONSTRAINT `chk_stock_movements_after` CHECK (`quantity_after_change` >= 0),
  CONSTRAINT `chk_stock_movements_delta` CHECK (`quantity_change` <> 0),
  CONSTRAINT `chk_stock_movements_direction` CHECK (
    (
      (`movement_type` IN ('INITIAL', 'RESTOCK', 'DISPENSE_REVERSAL'))
      AND (`quantity_change` > 0)
    )
    OR ((`movement_type` = 'DISPENSE') AND (`quantity_change` < 0))
    OR (`movement_type` = 'ADJUSTMENT')
  ),
  CONSTRAINT `chk_stock_movements_dispense_reference` CHECK (
    (`movement_type` NOT IN ('DISPENSE', 'DISPENSE_REVERSAL')) OR (`movement_reference_id` IS NOT NULL)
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
  UNIQUE KEY `uq_pharmacy_outbox_event_id` (`event_id`),
  KEY `idx_pharmacy_outbox_status_id` (`status`, `id`),

  CONSTRAINT `chk_pharmacy_outbox_event_type` CHECK (CHAR_LENGTH(TRIM(`event_type`)) > 0),
  CONSTRAINT `chk_pharmacy_outbox_failed_error` CHECK (
    (`status` <> 'FAILED')
    OR ((`last_error` IS NOT NULL) AND (CHAR_LENGTH(TRIM(`last_error`)) > 0))
  ),
  CONSTRAINT `chk_pharmacy_outbox_publish_state` CHECK (
    ((`status` = 'PUBLISHED') AND (`published_at` IS NOT NULL))
    OR ((`status` <> 'PUBLISHED') AND (`published_at` IS NULL))
  ),
  CONSTRAINT `chk_pharmacy_outbox_status` CHECK (`status` IN ('PENDING', 'PUBLISHED', 'FAILED')),
  CONSTRAINT `chk_pharmacy_outbox_version` CHECK (`version` >= 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
