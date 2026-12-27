from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    app_name: str = "FinGraph Intelligence API"
    app_env: str = "development"

    database_host: str = "localhost"
    database_port: int = 5432
    database_name: str = "fingraph"
    database_user: str = "fingraph"
    database_password: str = "local_dev_password"
    qdrant_url: str = "http://localhost:6333"

    # L'API seulement. Sans valeur par défaut pour les deux secrets : l'API refuse de démarrer s'ils manquent,
    # mais les scripts du terminal marchent sans eux.
    api_database_user: str = "rag_api"
    api_database_password: SecretStr | None = None
    jwt_secret: SecretStr | None = None
    cookie_secure: bool = True
    quota_guest: int = 5
    quota_all_guests: int = 30
    quota_user: int = 20

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @property
    def database_url(self) -> URL:
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.database_user,
            password=self.database_password,
            host=self.database_host,
            port=self.database_port,
            database=self.database_name,
        )

    @property
    def api_database_url(self) -> URL:
        """Le compte limité de l'API. PostgreSQL lui cache les discussions des autres."""
        password = self.api_database_password
        return self.database_url.set(
            username=self.api_database_user,
            password=password.get_secret_value() if password else None,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
