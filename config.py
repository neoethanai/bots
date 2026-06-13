from pathlib import Path
from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_verify_token: str = "myverify123"
    whatsapp_api_version: str = "v22.0"
    shop_name: str = "Juice & Snacks Corner"
    shop_city: str = "Ahmedabad"
    assistant_name: str = "JuiceBot"
    api_view_key: str = "changeme123"
    db_path: str = "data/juice_snack.db"
    log_level: str = "INFO"

    @property
    def whatsapp_base_url(self) -> str:
        return f"https://graph.facebook.com/{self.whatsapp_api_version}/{self.whatsapp_phone_number_id}/messages"

    model_config = {"env_file": str(Path(__file__).parent / ".env"), "case_sensitive": False, "extra": "ignore"}


@lru_cache()
def get_settings() -> Settings:
    return Settings()
