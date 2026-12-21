SET NAMES utf8mb4;
CREATE DATABASE IF NOT EXISTS `health` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE `health`;

CREATE TABLE `patient_medications` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `patient_user_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `medication_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `brand_name` VARCHAR(150) NOT NULL,
  `generic_name` VARCHAR(150) NOT NULL,
  `strength` VARCHAR(50) NOT NULL,
  `dosage_form` VARCHAR(24) NOT NULL,
  `unit` VARCHAR(16) NOT NULL,
  `quantity_on_hand` DECIMAL(12, 2) NOT NULL,
  `min_quantity` DECIMAL(12, 2) DEFAULT NULL,
  `status` VARCHAR(16) NOT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_patient_medications_patient_medication` (`patient_user_public_id`, `medication_public_id`),
  UNIQUE KEY `uq_patient_medications_public_id` (`public_id`),

  CONSTRAINT `chk_patient_medications_min_quantity` CHECK (
    (`min_quantity` IS NULL) OR (`min_quantity` >= 0)
  ),
  CONSTRAINT `chk_patient_medications_quantity` CHECK (`quantity_on_hand` >= 0),
  CONSTRAINT `chk_patient_medications_status` CHECK (`status` IN ('ACTIVE', 'STOPPED'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `dosage_schedules` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `patient_medication_id` BIGINT UNSIGNED NOT NULL,
  `status` VARCHAR(16) NOT NULL,
  `start_date` DATE NOT NULL,
  `end_date` DATE DEFAULT NULL,
  `timezone` VARCHAR(64) NOT NULL,
  `instructions` VARCHAR(500) DEFAULT NULL,
  `proposed_by` VARCHAR(150) DEFAULT NULL,
  `source_order_item_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL,
  `active_since` DATETIME(6) NOT NULL,
  `open_slot` BIGINT UNSIGNED
    GENERATED ALWAYS AS (
      (CASE WHEN (`status` IN ('ACTIVE', 'PAUSED'))
            THEN `patient_medication_id`
            ELSE NULL END)
    ) STORED,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_dosage_schedules_public_id` (`public_id`),
  UNIQUE KEY `uq_dosage_schedules_open_slot` (`open_slot`),
  KEY `idx_dosage_schedules_status` (`status`),
  KEY `idx_dosage_schedules_source_item` (`source_order_item_public_id`),
  KEY `idx_dosage_schedules_medication` (`patient_medication_id`, `id`),

  CONSTRAINT `fk_dosage_schedules_patient_medication`
    FOREIGN KEY (`patient_medication_id`) REFERENCES `patient_medications` (`id`)
    ON DELETE RESTRICT,

  CONSTRAINT `chk_dosage_schedules_dates` CHECK (
    (`end_date` IS NULL) OR (`end_date` >= `start_date`)
  ),
  CONSTRAINT `chk_dosage_schedules_ended` CHECK ((`status` <> 'ENDED') OR (`end_date` IS NOT NULL)),
  CONSTRAINT `chk_dosage_schedules_proposal` CHECK (
    (`status` NOT IN ('PROPOSED', 'DISMISSED')) OR (`proposed_by` IS NOT NULL)
  ),
  CONSTRAINT `chk_dosage_schedules_status` CHECK (
    `status` IN ('PROPOSED', 'ACTIVE', 'PAUSED', 'ENDED', 'DISMISSED')
  )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `patient_medication_acquisitions` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `patient_medication_id` BIGINT UNSIGNED NOT NULL,
  `order_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `order_item_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `pharmacy_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `pharmacy_name` VARCHAR(150) NOT NULL,
  `packs` SMALLINT NOT NULL,
  `pack_size` DECIMAL(10, 2) NOT NULL,
  `units_added` DECIMAL(12, 2) NOT NULL,
  `acquired_at` DATETIME(6) NOT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_acquisitions_order_item` (`order_item_public_id`),
  UNIQUE KEY `uq_acquisitions_public_id` (`public_id`),
  KEY `idx_acquisitions_patient_medication` (`patient_medication_id`, `acquired_at`),

  CONSTRAINT `fk_acquisitions_patient_medication`
    FOREIGN KEY (`patient_medication_id`) REFERENCES `patient_medications` (`id`)
    ON DELETE RESTRICT,

  CONSTRAINT `chk_acquisitions_packs` CHECK (`packs` > 0),
  CONSTRAINT `chk_acquisitions_units` CHECK (`units_added` > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `dose_schedule_days` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `schedule_id` BIGINT UNSIGNED NOT NULL,
  `day_of_week` SMALLINT NOT NULL,

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_dose_schedule_days_day` (`schedule_id`, `day_of_week`),

  CONSTRAINT `fk_dose_schedule_days_schedule`
    FOREIGN KEY (`schedule_id`) REFERENCES `dosage_schedules` (`id`)
    ON DELETE RESTRICT,

  CONSTRAINT `chk_dose_schedule_days_day` CHECK (`day_of_week` BETWEEN 1 AND 7)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `dose_times` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `schedule_id` BIGINT UNSIGNED NOT NULL,
  `time_of_day` TIME NOT NULL,
  `dose_amount` DECIMAL(8, 2) NOT NULL,

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_dose_times_public_id` (`public_id`),
  UNIQUE KEY `uq_dose_times_schedule_time` (`schedule_id`, `time_of_day`),

  CONSTRAINT `fk_dose_times_schedule`
    FOREIGN KEY (`schedule_id`) REFERENCES `dosage_schedules` (`id`)
    ON DELETE RESTRICT,

  CONSTRAINT `chk_dose_times_amount` CHECK (`dose_amount` > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `dose_logs` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `dose_time_id` BIGINT UNSIGNED NOT NULL,
  `patient_user_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `scheduled_date` DATE NOT NULL,
  `scheduled_at` DATETIME(6) NOT NULL,
  `status` VARCHAR(16) NOT NULL,
  `source` VARCHAR(16) NOT NULL,
  `dose_amount` DECIMAL(8, 2) NOT NULL,
  `taken_at` DATETIME(6) DEFAULT NULL,
  `recorded_at` DATETIME(6) NOT NULL,
  `note` VARCHAR(255) DEFAULT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_dose_logs_identity` (`dose_time_id`, `scheduled_date`),
  UNIQUE KEY `uq_dose_logs_public_id` (`public_id`),
  KEY `idx_dose_logs_patient_scheduled` (`patient_user_public_id`, `scheduled_at`),

  CONSTRAINT `fk_dose_logs_dose_time`
    FOREIGN KEY (`dose_time_id`) REFERENCES `dose_times` (`id`)
    ON DELETE RESTRICT,

  CONSTRAINT `chk_dose_logs_missed_source` CHECK ((`status` <> 'MISSED') OR (`source` = 'SYSTEM')),
  CONSTRAINT `chk_dose_logs_source` CHECK (`source` IN ('PATIENT', 'SYSTEM')),
  CONSTRAINT `chk_dose_logs_status` CHECK (`status` IN ('TAKEN', 'MISSED', 'SKIPPED')),
  CONSTRAINT `chk_dose_logs_taken_at` CHECK ((`status` = 'TAKEN') = (`taken_at` IS NOT NULL))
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
  UNIQUE KEY `uq_health_outbox_event_id` (`event_id`),
  KEY `idx_health_outbox_status_id` (`status`, `id`),

  CONSTRAINT `chk_health_outbox_event_type` CHECK (CHAR_LENGTH(TRIM(`event_type`)) > 0),
  CONSTRAINT `chk_health_outbox_failed_error` CHECK (
    (`status` <> 'FAILED')
    OR ((`last_error` IS NOT NULL) AND (CHAR_LENGTH(TRIM(`last_error`)) > 0))
  ),
  CONSTRAINT `chk_health_outbox_publish_state` CHECK (
    ((`status` = 'PUBLISHED') AND (`published_at` IS NOT NULL))
    OR ((`status` <> 'PUBLISHED') AND (`published_at` IS NULL))
  ),
  CONSTRAINT `chk_health_outbox_status` CHECK (`status` IN ('PENDING', 'PUBLISHED', 'FAILED')),
  CONSTRAINT `chk_health_outbox_version` CHECK (`version` >= 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `inbox_events` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `event_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `event_type` VARCHAR(128) NOT NULL,
  `source` VARCHAR(64) NOT NULL,
  `received_at` DATETIME(6) NOT NULL,
  `processed_at` DATETIME(6) NOT NULL,

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_health_inbox_event_id` (`event_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
