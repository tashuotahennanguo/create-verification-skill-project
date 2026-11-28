package com.company.orderhub.config;

import com.company.common.api.ErrorCode;
import com.company.common.exception.BizException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.stereotype.Component;
import org.springframework.util.StringUtils;
import org.springframework.web.servlet.HandlerInterceptor;

/**
 * 演示用轻量鉴权拦截器：
 * 支持以下两种方式之一传递当前用户身份（模拟网关透传或 Bearer Token）：
 * 1) Authorization: Bearer demo-token-<userId>
 * 2) X-User-Id: <userId>
 */
@Component
public class AuthInterceptor implements HandlerInterceptor {

    public static final String BEARER_PREFIX = "Bearer demo-token-";

    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) {
        String auth = request.getHeader("Authorization");
        String userId = null;
        if (StringUtils.hasText(auth) && auth.startsWith(BEARER_PREFIX)) {
            userId = auth.substring(BEARER_PREFIX.length()).trim();
        } else {
            String headerUser = request.getHeader("X-User-Id");
            if (StringUtils.hasText(headerUser)) {
                userId = headerUser.trim();
            }
        }

        if (!StringUtils.hasText(userId)) {
            throw new BizException(ErrorCode.UNAUTHORIZED,
                    "缺少认证信息，请传入 Authorization: Bearer demo-token-<userId> 或 X-User-Id");
        }
        UserContext.setUserId(userId);
        return true;
    }

    @Override
    public void afterCompletion(HttpServletRequest request, HttpServletResponse response, Object handler, Exception ex) {
        UserContext.clear();
    }
}
