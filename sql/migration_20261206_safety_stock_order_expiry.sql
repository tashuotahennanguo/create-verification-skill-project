-- 存量库一次性迁移脚本：商品安全库存 + 待支付订单超时时间
-- 执行示例: mysql -u root -p < sql/migration_20261206_safety_stock_order_expiry.sql

USE `order_hub`;

ALTER TABLE `t_product`
  ADD COLUMN `safety_stock` INT NOT NULL DEFAULT 0
    COMMENT '安全库存（下单可售量 = stock - safety_stock）' AFTER `stock`;

ALTER TABLE `t_order`
  ADD COLUMN `expires_at` DATETIME DEFAULT NULL
    COMMENT '待支付超时时间，NULL 表示永久有效（历史订单兼容）' AFTER `status`,
  ADD KEY `idx_order_status_expires` (`status`, `expires_at`);
