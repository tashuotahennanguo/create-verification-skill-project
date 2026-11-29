package com.example.orderdemo.repository;

import com.example.orderdemo.model.Order;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface OrderRepository extends JpaRepository<Order, Long> {

    List<Order> findByOrgIdOrderByIdDesc(String orgId);

    Optional<Order> findByIdAndOrgId(Long id, String orgId);
}
