SET NAMES utf8mb4;
CREATE DATABASE IF NOT EXISTS `notification` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE `notification`;

CREATE TABLE `notifications` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `recipient_user_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `type` VARCHAR(48) NOT NULL,
  `title` VARCHAR(150) NOT NULL,
  `message` VARCHAR(1000) NOT NULL,
  `priority` VARCHAR(8) NOT NULL,
  `entity_type` VARCHAR(32) DEFAULT NULL,
  `entity_public_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL,
  `source_event_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `read_at` DATETIME(6) DEFAULT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_notifications_public_id` (`public_id`),
  UNIQUE KEY `uq_notifications_event_recipient` (`source_event_id`, `recipient_user_public_id`),
  KEY `idx_notifications_recipient_created` (`recipient_user_public_id`, `created_at`),
  KEY `idx_notifications_recipient_unread` (`recipient_user_public_id`, `read_at`, `created_at`),

  CONSTRAINT `chk_notifications_priority` CHECK (`priority` IN ('LOW', 'NORMAL', 'HIGH')),
  CONSTRAINT `chk_notifications_title` CHECK (CHAR_LENGTH(TRIM(`title`)) > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE `inbox_events` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `event_id` CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `event_type` VARCHAR(128) NOT NULL,
  `source` VARCHAR(64) NOT NULL,
  `received_at` DATETIME(6) NOT NULL,
  `processed_at` DATETIME(6) NOT NULL,

  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_notification_inbox_event_id` (`event_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
