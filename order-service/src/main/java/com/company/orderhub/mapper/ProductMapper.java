package com.company.orderhub.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.company.orderhub.entity.Product;
import org.apache.ibatis.annotations.Param;

public interface ProductMapper extends BaseMapper<Product> {

    int deductStock(@Param("sku") String sku, @Param("quantity") int quantity);

    int deductStockAboveSafety(@Param("sku") String sku, @Param("quantity") int quantity);

    int restoreStock(@Param("sku") String sku, @Param("quantity") int quantity);

    int updateStatus(@Param("sku") String sku, @Param("status") String status);

    String selectStatusCurrentRead(@Param("sku") String sku);
}
