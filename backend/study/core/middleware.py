from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import Settings, normalize_origin


def origin_allowed(request: Request, settings: Settings) -> bool:
    origins = request.headers.getlist('origin')
    if not origins:
        return True  # 非浏览器客户端仍须通过会话与 CSRF 验证
    if len(origins) != 1:
        return False
    try:
        origin = normalize_origin(origins[0])
        if origin in settings.public_origins:
            return True
        # 本地开发支持 Vite 代理动态端口；生产只接受显式配置的来源。
        return not settings.production and origin == normalize_origin(
            f"{request.scope['scheme']}://{request.headers.get('host', '')}"
        )
    except ValueError:
        return False


def register_middlewares(app: FastAPI, settings: Settings) -> None:
    @app.middleware('http')
    async def policy(request, call_next):
        is_api = request.scope['path'].startswith('/api/')
        if is_api and request.method in {'POST', 'PUT', 'PATCH', 'DELETE'}:
            # 仅信任 Uvicorn 根据代理白名单确定的协议，确保登录签发 Secure Cookie。
            if settings.production and request.scope['scheme'] != 'https':
                return JSONResponse({'detail': '生产环境写入需要 HTTPS'}, status_code=403)
            if not origin_allowed(request, settings):
                return JSONResponse({'detail': '请求来源不匹配'}, status_code=403)
            if request.headers.get('sec-fetch-site') == 'cross-site':
                return JSONResponse({'detail': '拒绝跨站请求'}, status_code=403)
            try:
                raw_size = int(request.headers.get('content-length', '0'))
            except ValueError:
                return JSONResponse({'detail': '请求长度无效'}, status_code=400)
            if (
                raw_size < 0
                or raw_size > settings.max_body_bytes
                or (request.headers.get('transfer-encoding') and not raw_size)
            ):
                return JSONResponse({'detail': '请求过大或缺少长度'}, status_code=413)
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'no-referrer'
        if is_api:
            response.headers['Cache-Control'] = 'no-store'
        return response

    # 最后注册的中间件最先执行，先校验 Host 再使用请求头。
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(settings.allowed_hosts), www_redirect=False)
