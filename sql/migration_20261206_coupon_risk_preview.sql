-- 存量库一次性迁移脚本：优惠券限次/有效期 + 核销流水表
-- 执行示例: mysql -u root -p < sql/migration_20261206_coupon_risk_preview.sql

USE `order_hub`;

ALTER TABLE `t_coupon`
  ADD COLUMN `per_user_limit` INT NOT NULL DEFAULT 1 COMMENT '单用户限用次数' AFTER `remaining_count`,
  ADD COLUMN `expires_at` DATETIME DEFAULT NULL COMMENT '过期时间，NULL 表示永久有效' AFTER `status`;

CREATE TABLE IF NOT EXISTS `t_coupon_usage` (
  `id` BIGINT NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `coupon_code` VARCHAR(64) NOT NULL COMMENT '优惠券编码',
  `user_id` VARCHAR(64) NOT NULL COMMENT '使用用户ID',
  `order_no` VARCHAR(64) NOT NULL COMMENT '关联订单号（退券幂等键）',
  `status` VARCHAR(32) NOT NULL DEFAULT 'CONSUMED' COMMENT '状态: CONSUMED, RELEASED',
  `consumed_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '核销时间',
  `released_at` DATETIME DEFAULT NULL COMMENT '退券时间',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_usage_order_no` (`order_no`),
  KEY `idx_usage_coupon_user_status` (`coupon_code`, `user_id`, `status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='优惠券核销流水表';

-- 新增一张 ACTIVE 但已过期的种子券，用于有效期校验
INSERT INTO `t_coupon` (`code`, `name`, `min_order_cents`, `discount_cents`, `remaining_count`, `per_user_limit`, `status`, `expires_at`)
VALUES ('EXPIRED20', '已过期测试券', 20000, 2000, 10, 1, 'ACTIVE', '2020-01-01 00:00:00')
ON DUPLICATE KEY UPDATE
  `name` = VALUES(`name`),
  `min_order_cents` = VALUES(`min_order_cents`),
  `discount_cents` = VALUES(`discount_cents`),
  `remaining_count` = VALUES(`remaining_count`),
  `per_user_limit` = VALUES(`per_user_limit`),
  `status` = VALUES(`status`),
  `expires_at` = VALUES(`expires_at`);
