-- 存量库一次性迁移脚本：商品单用户累计限购 + 订单用户SKU限购索引
-- 执行示例: mysql -u root -p < sql/migration_20261213_product_purchase_limit.sql

USE `order_hub`;

ALTER TABLE `t_product`
  ADD COLUMN `per_user_limit` INT NOT NULL DEFAULT 0
    COMMENT '单用户累计限购件数，0 表示不限购' AFTER `safety_stock`;

ALTER TABLE `t_order`
  ADD KEY `idx_order_user_sku_status` (`user_id`, `sku`, `status`);
