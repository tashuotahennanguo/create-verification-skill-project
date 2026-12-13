-- Order Hub 数据库初始化脚本（MySQL 8.x）
-- 包含 order-service 与 pricing-risk-service 所需的业务表及种子数据
-- 执行示例: mysql -u root -p < sql/init.sql

CREATE DATABASE IF NOT EXISTS `order_hub`
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_unicode_ci;

USE `order_hub`;

CREATE TABLE IF NOT EXISTS `t_product` (
  `id` BIGINT NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `sku` VARCHAR(64) NOT NULL COMMENT '商品编码（唯一）',
  `name` VARCHAR(128) NOT NULL COMMENT '商品名称',
  `price_cents` BIGINT NOT NULL COMMENT '单价（分）',
  `stock` INT NOT NULL DEFAULT 0 COMMENT '可用库存',
  `safety_stock` INT NOT NULL DEFAULT 0 COMMENT '安全库存（下单可售量 = stock - safety_stock）',
  `per_user_limit` INT NOT NULL DEFAULT 0 COMMENT '单用户累计限购件数，0 表示不限购',
  `status` VARCHAR(32) NOT NULL DEFAULT 'ON_SALE' COMMENT '状态: ON_SALE, OFF_SALE',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_product_sku` (`sku`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='商品与库存表';

CREATE TABLE IF NOT EXISTS `t_coupon` (
  `id` BIGINT NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `code` VARCHAR(64) NOT NULL COMMENT '优惠券编码',
  `name` VARCHAR(128) NOT NULL COMMENT '优惠券名称',
  `min_order_cents` BIGINT NOT NULL DEFAULT 0 COMMENT '最低使用门槛（分）',
  `discount_cents` BIGINT NOT NULL COMMENT '立减金额（分）',
  `remaining_count` INT NOT NULL DEFAULT 0 COMMENT '剩余可核销次数',
  `per_user_limit` INT NOT NULL DEFAULT 1 COMMENT '单用户限用次数',
  `status` VARCHAR(32) NOT NULL DEFAULT 'ACTIVE' COMMENT '状态: ACTIVE, DISABLED',
  `expires_at` DATETIME DEFAULT NULL COMMENT '过期时间，NULL 表示永久有效',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_coupon_code` (`code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='优惠券表（pricing-risk-service 维护）';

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

CREATE TABLE IF NOT EXISTS `t_order` (
  `id` BIGINT NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `order_no` VARCHAR(64) NOT NULL COMMENT '业务订单号',
  `idempotency_key` VARCHAR(128) DEFAULT NULL COMMENT '幂等键',
  `user_id` VARCHAR(64) NOT NULL COMMENT '下单用户ID',
  `sku` VARCHAR(64) NOT NULL COMMENT '商品编码',
  `product_name` VARCHAR(128) NOT NULL COMMENT '下单时商品名称快照',
  `quantity` INT NOT NULL COMMENT '购买数量',
  `unit_price_cents` BIGINT NOT NULL COMMENT '单价快照（分）',
  `original_amount_cents` BIGINT NOT NULL COMMENT '原总价（分）',
  `discount_amount_cents` BIGINT NOT NULL DEFAULT 0 COMMENT '优惠金额（分）',
  `total_amount_cents` BIGINT NOT NULL COMMENT '实付总金额（分）',
  `coupon_code` VARCHAR(64) DEFAULT NULL COMMENT '使用的优惠券编码',
  `status` VARCHAR(32) NOT NULL DEFAULT 'PENDING_PAYMENT' COMMENT '状态: PENDING_PAYMENT, PAID, CANCELLED',
  `expires_at` DATETIME DEFAULT NULL COMMENT '待支付超时时间，NULL 表示永久有效（历史订单兼容）',
  `remark` VARCHAR(255) DEFAULT NULL COMMENT '备注',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_order_no` (`order_no`),
  UNIQUE KEY `uk_user_idempotency` (`user_id`, `idempotency_key`),
  KEY `idx_order_user_status` (`user_id`, `status`, `created_at`),
  KEY `idx_order_status_expires` (`status`, `expires_at`),
  KEY `idx_order_user_sku_status` (`user_id`, `sku`, `status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='订单表';

CREATE TABLE IF NOT EXISTS `t_order_event_log` (
  `id` BIGINT NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `event_id` VARCHAR(64) NOT NULL COMMENT '事件唯一ID',
  `order_no` VARCHAR(64) NOT NULL COMMENT '关联订单号',
  `event_type` VARCHAR(32) NOT NULL COMMENT '事件类型: ORDER_CREATED, ORDER_PAID, ORDER_CANCELLED',
  `payload` TEXT NOT NULL COMMENT 'RocketMQ 消息内容 JSON',
  `consumed_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '消费落库时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_event_id` (`event_id`),
  KEY `idx_event_order_no` (`order_no`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='RocketMQ 订单事件消费审计表';

-- 种子商品数据（幂等写入）
INSERT INTO `t_product` (`sku`, `name`, `price_cents`, `stock`, `status`)
VALUES
  ('SKU-1001', '机械键盘 Pro', 49900, 50, 'ON_SALE'),
  ('SKU-1002', '人体工学无线鼠标', 19900, 100, 'ON_SALE'),
  ('SKU-1003', '限量版纪念显示器支架', 29900, 5, 'ON_SALE'),
  ('SKU-9999', '已下架测试商品', 9900, 10, 'OFF_SALE')
ON DUPLICATE KEY UPDATE
  `name` = VALUES(`name`),
  `price_cents` = VALUES(`price_cents`),
  `stock` = VALUES(`stock`),
  `status` = VALUES(`status`);

-- 种子优惠券数据（供 pricing-risk-service RPC 核销与释放）
INSERT INTO `t_coupon` (`code`, `name`, `min_order_cents`, `discount_cents`, `remaining_count`, `per_user_limit`, `status`, `expires_at`)
VALUES
  ('SAVE20', '满200减20元券', 20000, 2000, 100, 1, 'ACTIVE', NULL),
  ('VIP50', '满500减50元券', 50000, 5000, 20, 1, 'ACTIVE', NULL),
  ('EXPIRED10', '已停用测试券', 1000, 1000, 10, 1, 'DISABLED', NULL),
  ('EXPIRED20', '已过期测试券', 20000, 2000, 10, 1, 'ACTIVE', '2020-01-01 00:00:00')
ON DUPLICATE KEY UPDATE
  `name` = VALUES(`name`),
  `min_order_cents` = VALUES(`min_order_cents`),
  `discount_cents` = VALUES(`discount_cents`),
  `remaining_count` = VALUES(`remaining_count`),
  `per_user_limit` = VALUES(`per_user_limit`),
  `status` = VALUES(`status`),
  `expires_at` = VALUES(`expires_at`);

-- 种子订单数据（供查询与跨用户隔离验证）
INSERT INTO `t_order` (`order_no`, `idempotency_key`, `user_id`, `sku`, `product_name`, `quantity`, `unit_price_cents`, `original_amount_cents`, `discount_amount_cents`, `total_amount_cents`, `coupon_code`, `status`, `remark`)
VALUES
  ('ORD-SEED-0001', 'seed-key-0001', 'buyer-1', 'SKU-1001', '机械键盘 Pro', 1, 49900, 49900, 2000, 47900, 'SAVE20', 'PAID', '种子已支付订单'),
  ('ORD-SEED-0002', 'seed-key-0002', 'buyer-1', 'SKU-1002', '人体工学无线鼠标', 2, 19900, 39800, 0, 39800, NULL, 'PENDING_PAYMENT', '种子待支付订单')
ON DUPLICATE KEY UPDATE
  `status` = VALUES(`status`);
