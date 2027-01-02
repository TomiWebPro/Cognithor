from __future__ import annotations
import datetime
import random
import time
from typing import Optional

from log_service import LogService

from secure_db_service import SecureDbService

from . import chatgpt_plan, claude_code
from .config import EndpointSettings
from log_service.database import LogDatabase

from .database import Tracker
from .models import EndpointStatus, Message, ProviderRecord
from .providers import HttpProvider, UsageInfo


class EndpointManager:
    def __init__(
        self,
        tracker: Optional[Tracker] = None,
        settings: Optional[EndpointSettings] = None,
        log_service: Optional[LogService] = None,
        svc: Optional[SecureDbService] = None,
    ):
        self.tracker = tracker or Tracker(svc=svc)
        if log_service is not None:
            self.log = log_service
        elif svc is not None:
            self.log = LogService(
                database=LogDatabase(use_encryption=svc.use_encryption),
            )
        else:
            self.log = LogService()
        self.settings = settings or EndpointSettings(
            tracker=self.tracker, log_service=self.log,
        )
        self._instances: dict[str, HttpProvider] = {}
        self.chatgpt = chatgpt_plan.ChatGptPlan(getattr(self.tracker, "_svc", None))
        self.chatgpt.on_ready = self._add_chatgpt

    def _get_provider_instance(self, name: str) -> HttpProvider:
        if name not in self._instances:
            record = self.tracker.get_provider(name)
            if record is None:
                raise ValueError(f"Unknown provider: {name}")
            try:
                from endpoint.provider_sync import ensure_session_headers
                if ensure_session_headers(record):
                    self.tracker.save_provider(record)
            except Exception:
                pass
            # Issue #300: the provider must share the manager's logger.
            # A default-constructed LogService opens the same path WITHOUT
            # encryption and its _init_db unlinks ("recovers") the encrypted
            # audit log on first use.
            if record.auth_type == claude_code.AUTH_TYPE:
                self._instances[name] = claude_code.ClaudeCodeProvider(record)
            else:
                instance = HttpProvider(record, log_service=self.log)
                instance.plan_token = self.chatgpt.access_token
                self._instances[name] = instance
        return self._instances[name]

    def plan_models(self, record: ProviderRecord) -> Optional[list[dict]]:
        """What the user's plan offers; None for providers without a plan."""
        if record.auth_type == chatgpt_plan.AUTH_TYPE:
            return self.chatgpt.models()
        if record.auth_type == claude_code.AUTH_TYPE:
            return claude_code.MODELS
        return None

    def plan_provider(self, auth_type: str) -> Optional[ProviderRecord]:
        """The provider that runs on a plan, whatever its name."""
        return next((p for p in self.tracker.list_providers() if p.auth_type == auth_type), None)

    def _add_chatgpt(self) -> None:
        self.add_plan(chatgpt_plan.provider_record())

    def add_plan(self, fresh: ProviderRecord) -> ProviderRecord:
        """Makes a plan a provider, or adds the models it has got since."""
        from .model_catalog import change_models
        record = self.plan_provider(fresh.auth_type) or fresh
        if record.id is None and self.tracker.get_provider(record.name) is not None:
            record.name += "-plan"
        offered = self.plan_models(record)
        change_models(record, [m["id"] for m in offered], [], plan=offered)
        self.register_provider(record)
        return record

    def _drop_provider_instance(self, name: str) -> None:
        instance = self._instances.pop(name, None)
        if instance is not None:
            instance.close()

    def close(self) -> None:
        """Release pooled HTTP clients for all cached provider instances."""
        for name in list(self._instances):
            self._drop_provider_instance(name)

    def chat(
        self,
        messages: list[Message],
        provider: Optional[str] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        context: Optional[str] = None,
        on_delta=None,
    ) -> tuple[str, UsageInfo]:
        if provider is None:
            active = self.tracker.get_active_provider()
            if active is None:
                all_providers = self.tracker.list_providers()
                if not all_providers:
                    self.log.error("No provider configured", folder="endpoint")
                    raise RuntimeError("No provider configured")
                provider = all_providers[0].name
            else:
                provider = active.name

        instance = self._get_provider_instance(provider)
        try:
            if on_delta is not None:
                content, usage = instance.chat(
                    messages, model, temperature, max_tokens, on_delta=on_delta,
                )
            else:
                content, usage = instance.chat(messages, model, temperature, max_tokens)
        except Exception as exc:
            self.log.log_exception(
                exc, folder="endpoint", file=__file__,
                message=f"Chat failed for provider={provider} model={model}",
            )
            raise

        self.tracker.record_usage(
            provider=provider,
            model=usage.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cost=usage.cost,
            duration_ms=usage.duration_ms,
            status="completed",
            context=context,
            agent_id=context,
        )
        self.log.normal_operation(
            f"Chat completed provider={provider} model={usage.model} tokens_in={usage.input_tokens} tokens_out={usage.output_tokens}",
            folder="endpoint", file=__file__,
        )
        return content, usage

    def chat_with_fallback(
        self,
        messages: list[Message],
        preferred: Optional[str] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        context: Optional[str] = None,
    ) -> tuple[str, UsageInfo, str]:
        providers = [p.name for p in self.tracker.list_providers()]
        if not providers:
            raise RuntimeError("No provider configured")

        ordered = []
        if preferred:
            ordered.append(preferred)
        ordered.extend(p for p in providers if p != preferred)

        last_error = None
        for name in ordered:
            try:
                content, usage = self.chat(messages, name, model, temperature, max_tokens, context)
                self.log.notify(
                    f"Fallback succeeded with {name}",
                    folder="endpoint", file=__file__,
                )
                return content, usage, name
            except Exception as exc:
                self.log.warning(
                    f"Fallback provider={name} failed: {exc}",
                    folder="endpoint", file=__file__,
                )
                last_error = exc
                continue

        self.log.error(
            f"All providers failed. Last error: {last_error}",
            folder="endpoint", file=__file__,
        )
        raise RuntimeError(f"All providers failed. Last error: {last_error}")

    def chat_with_round_robin(
        self,
        messages: list[Message],
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        context: Optional[str] = None,
    ) -> tuple[str, UsageInfo, str]:
        providers = [p.name for p in self.tracker.list_providers()]
        if not providers:
            self.log.error("No provider configured for round-robin", folder="endpoint", file=__file__)
            raise RuntimeError("No provider configured")
        name = random.choice(providers)
        self.log.normal_operation(
            f"Round-robin selected provider={name}",
            folder="endpoint", file=__file__,
        )
        content, usage = self.chat(messages, name, model, temperature, max_tokens, context)
        return content, usage, name

    def check_status(self, name: str) -> EndpointStatus:
        status = EndpointStatus(provider=name)
        try:
            instance = self._get_provider_instance(name)
            start = time.perf_counter()
            _, usage = instance.chat(
                [Message(role="user", content="hello")],
                max_tokens=64,
            )
            status.latency_ms = (time.perf_counter() - start) * 1000
            # Reasoning models spend output_tokens on thinking (e.g. 16 for a
            # trivial ping), so availability is "the endpoint answered and
            # accounted >=1 output token", not exactly 1.
            status.available = usage.output_tokens >= 1
            if status.available:
                self.log.normal_operation(
                    f"Health check passed provider={name} latency={status.latency_ms:.0f}ms",
                    folder="endpoint", file=__file__,
                )
            else:
                status.error = f"Expected at least 1 token, got {usage.output_tokens}"
        except Exception as exc:
            status.available = False
            status.error = str(exc)
            self.log.warning(
                f"Health check failed provider={name}: {exc}",
                folder="endpoint", file=__file__,
            )
        status.last_checked = datetime.datetime.now(datetime.timezone.utc).isoformat()
        return status

    def test_model(self, name: str, model_name: str) -> dict:
        record = self.tracker.get_provider(name)
        if record is None:
            raise ValueError(f"Unknown provider: {name}")
        if model_name not in record.models:
            raise ValueError(f"Model '{model_name}' not found in provider '{name}'")

        instance = self._get_provider_instance(name)
        start = time.perf_counter()
        try:
            _, usage = instance.chat(
                [Message(role="user", content="hello")],
                model=model_name,
                max_tokens=64,
            )
            latency_ms = (time.perf_counter() - start) * 1000
            # See check_status: reasoning tokens make "exactly 1" wrong.
            passed = usage.output_tokens >= 1
            result = {"available": passed, "latency_ms": latency_ms, "output_tokens": usage.output_tokens}
            if not passed:
                result["error"] = f"Expected at least 1 token, got {usage.output_tokens}"
        except Exception as exc:
            result = {"available": False, "latency_ms": None, "output_tokens": 0, "error": str(exc)}

        # Issue #286: a "test" is a read-only health probe. It must NOT rewrite
        # active_models/is_active in the shared tracker (that is what
        # get_active_provider() serves production chat from) — activation and
        # deactivation happen only through the explicit PUT /providers route.
        # The cached instance is still dropped so the probe cannot poison
        # subsequent chats with a half-open client.
        self._drop_provider_instance(name)

        result["last_checked"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        return result

    def check_all(self) -> list[EndpointStatus]:
        return [self.check_status(p.name) for p in self.tracker.list_providers()]

    def register_provider(self, record: ProviderRecord) -> None:
        self.tracker.save_provider(record)
        self._drop_provider_instance(record.name)
        self.log.notify(
            f"Provider registered: {record.name}",
            folder="endpoint", file=__file__,
        )

    def delete_provider(self, name: str) -> bool:
        try:
            if not self.tracker.delete_provider(name):
                return False
            self._drop_provider_instance(name)
            self.log.notify(
                f"Provider deleted: {name}",
                folder="endpoint", file=__file__,
            )
            return True
        except Exception as exc:
            self.log.error(
                f"Failed to delete provider {name}: {exc}",
                folder="endpoint", file=__file__,
            )
            return False
