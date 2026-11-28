package com.company.orderhub.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("t_order_event_log")
public class OrderEventLog {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String eventId;
    private String orderNo;
    private String eventType;
    private String payload;
    private LocalDateTime consumedAt;
}
