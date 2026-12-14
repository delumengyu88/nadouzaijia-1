import ipaddress
from functools import lru_cache

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class TrustedProxies:
    """Comma-separated proxy IPs and CIDRs. An empty value trusts no proxy."""

    @staticmethod
    def parse(value: str) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
        networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        for part in value.split(","):
            token = part.strip()
            if not token:
                continue
            try:
                if "/" in token:
                    network = ipaddress.ip_network(token, strict=True)
                else:
                    address = ipaddress.ip_address(token)
                    network = ipaddress.ip_network(f"{address}/{address.max_prefixlen}")
            except ValueError as exc:
                raise ValueError(
                    "NADOU_TRUSTED_PROXIES entries must be IP addresses or CIDR networks"
                ) from exc
            networks.append(network)
        return tuple(networks)


class Settings(BaseSettings):
    """Runtime settings. The database default matches docker-compose and is local only."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg://nadou:nadou_dev_password@localhost:5432/nadou"
    app_env: str = "local"
    stop_words_path: str = Field(default="", validation_alias="NADOU_STOP_WORDS_PATH")
    allow_dev_seed: bool = Field(
        default=False,
        validation_alias=AliasChoices("NADOU_ALLOW_DEV_SEED"),
    )
    dingtalk_webhook_url: str = Field(
        default="",
        validation_alias=AliasChoices("NADOU_DINGTALK_WEBHOOK_URL"),
    )
    dingtalk_webhook_secret: str = Field(
        default="",
        validation_alias=AliasChoices("NADOU_DINGTALK_WEBHOOK_SECRET"),
    )
    # 订单变动群通知。与上面的运维失败告警分开，不要复用同一机器人。
    # 默认关闭。地址或签名为空时只把通知写入发件箱，不请求钉钉。
    biz_notify_enabled: bool = Field(default=False, validation_alias="NADOU_BIZ_NOTIFY_ENABLED")
    biz_dingtalk_webhook_url: str = Field(
        default="",
        validation_alias="NADOU_BIZ_DINGTALK_WEBHOOK_URL",
    )
    biz_dingtalk_webhook_secret: SecretStr = Field(
        default=SecretStr(""),
        validation_alias="NADOU_BIZ_DINGTALK_WEBHOOK_SECRET",
    )
    # 工作通知用企业内部应用，不走群机器人。AgentId 为空或收件人解析失败时，
    # 这一行按失败重试并最终告警，不中断 drain。群消息照常。
    dingtalk_app_key: str = Field(default="", validation_alias="NADOU_DINGTALK_APP_KEY")
    dingtalk_app_secret: SecretStr = Field(
        default=SecretStr(""),
        validation_alias="NADOU_DINGTALK_APP_SECRET",
    )
    dingtalk_agent_id: str = Field(default="", validation_alias="NADOU_DINGTALK_AGENT_ID")
    # 逗号分隔的 userid。空则用下面的 unionId 换 userid，并缓存在进程内存。
    dingtalk_notify_userids: str = Field(
        default="",
        validation_alias="NADOU_DINGTALK_NOTIFY_USERIDS",
    )
    dingtalk_todo_executor_unionids: str = Field(
        default="",
        validation_alias="NADOU_DINGTALK_TODO_EXECUTOR_UNIONIDS",
    )
    dingtalk_todo_creator_unionid: str = Field(
        default="",
        validation_alias="NADOU_DINGTALK_TODO_CREATOR_UNIONID",
    )
    # 默认关闭。打开后这三类事件改回创建待办，不再发工作通知。
    dingtalk_todo_enabled: bool = Field(
        default=False,
        validation_alias="NADOU_DINGTALK_TODO_ENABLED",
    )
    # 工作通知按钮和待办详情都跳到后台订单列表。只写来源，不要带路径，也不要写真实域名进仓库。
    admin_base_url: str = Field(default="", validation_alias="NADOU_ADMIN_BASE_URL")
    task_export_path: str = Field(
        default="",
        validation_alias=AliasChoices("NADOU_TASK_EXPORT_PATH"),
    )
    xpay_env: int | None = Field(default=None, ge=0, le=1, validation_alias="NADOU_XPAY_ENV")
    xpay_offer: str = Field(default="", validation_alias="NADOU_XPAY_OFFER_ID")
    xpay_live_key: SecretStr = Field(default=SecretStr(""), validation_alias="NADOU_XPAY_LIVE_KEY")
    xpay_sandbox_key: SecretStr = Field(
        default=SecretStr(""), validation_alias="NADOU_XPAY_SANDBOX_KEY"
    )
    xpay_products: dict[str, str] = Field(
        default_factory=dict, validation_alias="NADOU_XPAY_PRODUCTS"
    )
    # Enable sales only after the existing receiver's authenticated refund route is verified.
    diamond_refund_route_verified: bool = Field(
        default=False, validation_alias="NADOU_XPAY_DIAMOND_REFUND_ROUTE_VERIFIED"
    )
    xpay_push_token: SecretStr = Field(
        default=SecretStr(""), validation_alias="NADOU_XPAY_PUSH_TOKEN"
    )
    xpay_push_aes: SecretStr = Field(default=SecretStr(""), validation_alias="NADOU_XPAY_PUSH_AES")
    wx_appid: str = Field(default="", validation_alias="NADOU_WX_APPID")
    wx_appsecret: SecretStr = Field(default=SecretStr(""), validation_alias="NADOU_WX_APPSECRET")
    wechat_mch_id: str = Field(default="", validation_alias="NADOU_WECHAT_MCH_ID")
    wechat_api_v3_key: SecretStr = Field(
        default=SecretStr(""),
        validation_alias="NADOU_WECHAT_API_V3_KEY",
    )
    wechat_mch_private_key_path: str = Field(
        default="",
        validation_alias="NADOU_WECHAT_MCH_PRIVATE_KEY_PATH",
    )
    wechat_mch_cert_serial: str = Field(
        default="",
        validation_alias="NADOU_WECHAT_MCH_CERT_SERIAL",
    )
    wechat_pay_public_key_path: str = Field(
        default="",
        validation_alias="NADOU_WECHAT_PAY_PUBLIC_KEY_PATH",
    )
    wechat_pay_public_key_id: str = Field(
        default="",
        validation_alias="NADOU_WECHAT_PAY_PUBLIC_KEY_ID",
    )
    wechat_notify_url: str = Field(default="", validation_alias="NADOU_WECHAT_NOTIFY_URL")
    wechat_pay_test_tier: bool = Field(
        default=False,
        validation_alias="NADOU_WECHAT_PAY_TEST_TIER",
    )
    wechat_pay_test_users: str = Field(
        default="",
        validation_alias="NADOU_WECHAT_PAY_TEST_USERS",
    )
    data_source: str = Field(
        default="unverified",
        validation_alias=AliasChoices("NADOU_DATA_SOURCE"),
    )
    trusted_proxies: str = Field(
        default="127.0.0.1",
        validation_alias=AliasChoices("NADOU_TRUSTED_PROXIES"),
    )
    # Experience-build switch. Only the exact value "1" enables it. Production stays "0".
    # Delete this field with src/nadou/devtools before review.
    trial_tools: str = Field(default="0", validation_alias="NADOU_TRIAL_TOOLS")

    # Hit frames from W2's private COS export (see nadou.cos_frames). All five
    # NADOU_FRAMES_COS_* values must be set; otherwise no frames are served, as before.
    frames_cos_secret_id: str = Field(default="", validation_alias="NADOU_FRAMES_COS_SECRET_ID")
    frames_cos_secret_key: SecretStr = Field(
        default=SecretStr(""), validation_alias="NADOU_FRAMES_COS_SECRET_KEY"
    )
    frames_cos_bucket: str = Field(default="", validation_alias="NADOU_FRAMES_COS_BUCKET")
    frames_cos_region: str = Field(default="", validation_alias="NADOU_FRAMES_COS_REGION")
    frames_cos_prefix: str = Field(default="", validation_alias="NADOU_FRAMES_COS_PREFIX")
    frames_cache_dir: str = Field(
        default="/tmp/nadou-frames", validation_alias="NADOU_FRAMES_CACHE_DIR"
    )
    frames_cache_max_mb: int = Field(
        default=2048, ge=0, validation_alias="NADOU_FRAMES_CACHE_MAX_MB"
    )

    # v3.7 backend. Legacy membership / age-band / invite routes stay off unless set to 1.
    legacy_membership: bool = Field(default=False, validation_alias="NADOU_LEGACY_MEMBERSHIP")
    # New private bucket for copied screenshots, blurred copies and deliverable PDFs.
    v3_cos_secret_id: str = Field(default="", validation_alias="NADOU_V3_COS_SECRET_ID")
    v3_cos_secret_key: SecretStr = Field(
        default=SecretStr(""), validation_alias="NADOU_V3_COS_SECRET_KEY"
    )
    v3_cos_bucket: str = Field(default="", validation_alias="NADOU_V3_COS_BUCKET")
    v3_cos_region: str = Field(default="", validation_alias="NADOU_V3_COS_REGION")
    v3_local_storage_dir: str = Field(
        default="/tmp/nadou-v3-storage", validation_alias="NADOU_V3_LOCAL_STORAGE_DIR"
    )
    # W3 source (视频消消乐入库数据, 大刀账号下的 COS 桶, 跨账号只读). Empty: no remote pull;
    # ``v3-w3-import --source DIR`` still reads a local copy.
    w3_cos_secret_id: str = Field(default="", validation_alias="NADOU_W3_COS_SECRET_ID")
    w3_cos_secret_key: SecretStr = Field(
        default=SecretStr(""), validation_alias="NADOU_W3_COS_SECRET_KEY"
    )
    w3_cos_bucket: str = Field(default="", validation_alias="NADOU_W3_COS_BUCKET")
    w3_cos_region: str = Field(default="ap-beijing", validation_alias="NADOU_W3_COS_REGION")
    w3_matrix_key: str = Field(
        default="w2-index-export/片名平台矩阵.csv", validation_alias="NADOU_W3_MATRIX_KEY"
    )
    w3_manifest_key: str = Field(
        default="w2-index-export/frames_manifest.json", validation_alias="NADOU_W3_MANIFEST_KEY"
    )
    w3_frames_prefix: str = Field(
        default="w2-index-export", validation_alias="NADOU_W3_FRAMES_PREFIX"
    )
    # Full task catalog (task_id, filename, completed_at, 网络类型, status).
    w3_tasks_key: str = Field(
        default="w2-index-export/任务列表.csv", validation_alias="NADOU_W3_TASKS_KEY"
    )
    w3_tasks_latest_key: str = Field(
        default="w2-index-export/task_status_latest.csv",
        validation_alias="NADOU_W3_TASKS_LATEST_KEY",
    )
    w3_frames_index_key: str = Field(
        default="w2-index-export/节目_平台_帧路径对照.csv",
        validation_alias="NADOU_W3_FRAMES_INDEX_KEY",
    )
    # Keep off unless staff explicitly enable a copy into the destination bucket.
    w3_copy_frames: str = Field(default="0", validation_alias="NADOU_W3_COPY_FRAMES")
    w3_source_dir: str = Field(default="", validation_alias="NADOU_W3_SOURCE_DIR")
    # In-memory cache (per web worker) for processed screenshots: cropped + watermarked shots
    # and cropped blur thumbs. 0 turns it off. Nothing is written to COS, the DB or disk.
    frame_cache_mb: int = Field(default=64, ge=0, le=1024, validation_alias="NADOU_FRAME_CACHE_MB")
    # Notify URLs for v3 orders. Empty: derived from NADOU_WECHAT_NOTIFY_URL's origin.
    wechat_notify_url_v3: str = Field(default="", validation_alias="NADOU_WECHAT_NOTIFY_URL_V3")
    wechat_refund_notify_url: str = Field(
        default="", validation_alias="NADOU_WECHAT_REFUND_NOTIFY_URL"
    )
    # Production refuses test tiers unless this is exactly 1 (a deliberate live test).
    allow_prod_test_tier: str = Field(default="0", validation_alias="NADOU_ALLOW_PROD_TEST_TIER")
    # 大刀 recognition service. Both empty = image/PDF path is off (text/Excel still work).
    recognize_base_url: str = Field(default="", validation_alias="NADOU_RECOGNIZE_BASE_URL")
    recognize_hmac_secret: SecretStr = Field(
        default=SecretStr(""), validation_alias="NADOU_RECOGNIZE_HMAC_SECRET"
    )
    recognize_timeout: float = Field(
        default=30.0, ge=1, le=120, validation_alias="NADOU_RECOGNIZE_TIMEOUT"
    )
    recognize_dir: str = Field(default="", validation_alias="NADOU_RECOGNIZE_DIR")
    # 片名自动复核（python -m nadou v3-auto-verify）。OpenAI 兼容的视觉 Chat Completions 接口，
    # 默认阿里云百炼。密钥没有默认值，没配置时命令直接报错，不会静默跳过。
    vlm_verify_base_url: str = Field(
        default="https://dashscope.aliyuncs.com/compatible-mode/v1",
        validation_alias="VLM_VERIFY_BASE_URL",
    )
    vlm_verify_api_key: SecretStr = Field(
        default=SecretStr(""), validation_alias="VLM_VERIFY_API_KEY"
    )
    vlm_verify_model: str = Field(default="qwen3.5-ocr", validation_alias="VLM_VERIFY_MODEL")
    vlm_verify_daily_limit: int = Field(
        default=500, ge=0, le=1_000_000, validation_alias="VLM_VERIFY_DAILY_LIMIT"
    )
    vlm_verify_confidence_threshold: float = Field(
        default=0.85, ge=0, le=1, validation_alias="VLM_VERIFY_CONFIDENCE_THRESHOLD"
    )

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() in {"production", "prod"}

    @property
    def w3_copy_frames_enabled(self) -> bool:
        return self.w3_copy_frames.strip().lower() in {"1", "true", "yes", "on"}

    @property
    def w3_cos_configured(self) -> bool:
        return all(
            (
                self.w3_cos_secret_id.strip(),
                self.w3_cos_secret_key.get_secret_value().strip(),
                self.w3_cos_bucket.strip(),
                self.w3_cos_region.strip(),
            )
        )

    @property
    def v3_cos_configured(self) -> bool:
        return all(
            (
                self.v3_cos_secret_id.strip(),
                self.v3_cos_secret_key.get_secret_value().strip(),
                self.v3_cos_bucket.strip(),
                self.v3_cos_region.strip(),
            )
        )

    @property
    def frames_configured(self) -> bool:
        return all(
            (
                self.frames_cos_secret_id.strip(),
                self.frames_cos_secret_key.get_secret_value().strip(),
                self.frames_cos_bucket.strip(),
                self.frames_cos_region.strip(),
                self.frames_cos_prefix.strip(),
            )
        )

    @property
    def recognize_configured(self) -> bool:
        return bool(
            self.recognize_base_url.strip()
            and self.recognize_hmac_secret.get_secret_value().strip()
        )

    @property
    def demo_data(self) -> bool:
        return self.app_env in {"local", "test"} and self.data_source == "demo"

    @field_validator("trusted_proxies")
    @classmethod
    def _trusted_proxies_are_networks(cls, value: str) -> str:
        TrustedProxies.parse(value)
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
