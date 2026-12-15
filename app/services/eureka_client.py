"""
Lightweight Netflix Eureka REST client using httpx.
Registers this FastAPI microservice with Eureka on startup, sends 30s heartbeats,
and deregisters cleanly on shutdown.
"""

import asyncio
import logging
import socket
import httpx

from app.config import settings

logger = logging.getLogger(__name__)


class EurekaServiceClient:
    """Manages Eureka registration, heartbeats, and deregistration."""

    def __init__(self):
        self._registered = False
        self._heartbeat_task: asyncio.Task | None = None

    @property
    def app_name(self) -> str:
        return (settings.EUREKA_APP_NAME or "CUSTOMER-SUPPORT-SERVICE").upper()

    @property
    def instance_ip(self) -> str:
        """Return a routable address for this instance inside the Docker network."""
        configured_ip = (settings.EUREKA_INSTANCE_IP or "").strip()
        if configured_ip and configured_ip not in {"127.0.0.1", "localhost", "0.0.0.0"}:
            return configured_ip

        hostname = (settings.EUREKA_INSTANCE_HOSTNAME or "").strip()
        if hostname:
            try:
                resolved_ip = socket.gethostbyname(hostname)
                if resolved_ip and resolved_ip not in {"127.0.0.1", "0.0.0.0"}:
                    return resolved_ip
            except OSError as exc:
                logger.debug("Could not resolve Eureka instance hostname '%s': %s", hostname, exc)

        return configured_ip or "127.0.0.1"

    @property
    def instance_id(self) -> str:
        return f"{self.instance_ip}:{self.app_name.lower()}:{settings.PORT}"

    def _base_url(self) -> str:
        return settings.EUREKA_SERVER_URL.rstrip("/")

    def _build_payload(self) -> dict:
        ip = self.instance_ip
        port = settings.PORT
        vip = self.app_name.lower()
        base = f"http://{ip}:{port}"
        return {
            "instance": {
                "instanceId": self.instance_id,
                "hostName": settings.EUREKA_INSTANCE_HOSTNAME or ip,
                "app": self.app_name,
                "ipAddr": ip,
                "status": "UP",
                "overriddenStatus": "UNKNOWN",
                "port": {"$": port, "@enabled": "true"},
                "securePort": {"$": 443, "@enabled": "false"},
                "countryId": 1,
                "dataCenterInfo": {
                    "@class": "com.netflix.appinfo.InstanceInfo$DefaultDataCenterInfo",
                    "name": "MyOwn",
                },
                "leaseInfo": {
                    "renewalIntervalInSecs": 30,
                    "durationInSecs": 90,
                },
                "metadata": {
                    "management.port": str(port),
                },
                "homePageUrl": f"{base}/",
                "statusPageUrl": f"{base}/",
                "healthCheckUrl": f"{base}/health",
                "vipAddress": vip,
                "secureVipAddress": vip,
                "isCoordinatingDiscoveryServer": "false",
            }
        }

    async def register(self) -> bool:
        """Registers this service instance with Netflix Eureka."""
        if not settings.EUREKA_REGISTER_WITH_EUREKA:
            return False

        url = f"{self._base_url()}/apps/{self.app_name}"
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.post(
                    url,
                    json=self._build_payload(),
                    headers={"Content-Type": "application/json", "Accept": "application/json"},
                )
            if resp.status_code in (200, 204):
                self._registered = True
                logger.info(
                    "Registered '%s' (%s) with Eureka at %s",
                    self.app_name,
                    self.instance_id,
                    self._base_url(),
                )
                return True
            logger.warning(
                "Eureka registration returned HTTP %s: %s",
                resp.status_code,
                resp.text[:200],
            )
        except Exception as exc:
            logger.warning("Could not register with Eureka (%s): %s", self._base_url(), exc)
        return False

    async def send_heartbeat(self) -> bool:
        """Sends a single Eureka lease renewal heartbeat."""
        url = f"{self._base_url()}/apps/{self.app_name}/{self.instance_id}"
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.put(url)
            if resp.status_code == 200:
                self._registered = True
                return True
            if resp.status_code == 404:
                self._registered = False
                return await self.register()
        except Exception as exc:
            logger.debug("Eureka heartbeat failed: %s", exc)
        return False

    async def _heartbeat_loop(self) -> None:
        """Background loop sending Eureka heartbeats every 30 seconds."""
        while True:
            await asyncio.sleep(30)
            if not self._registered:
                await self.register()
            else:
                await self.send_heartbeat()

    async def start(self) -> None:
        """Registers with Eureka and starts background heartbeat renewal."""
        if not settings.EUREKA_REGISTER_WITH_EUREKA:
            return
        await self.register()
        if self._heartbeat_task is None or self._heartbeat_task.done():
            self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

    async def stop(self) -> None:
        """Stops heartbeats and deregisters instance from Eureka."""
        if self._heartbeat_task is not None:
            self._heartbeat_task.cancel()
            try:
                await self._heartbeat_task
            except asyncio.CancelledError:
                pass
            self._heartbeat_task = None

        if self._registered:
            url = f"{self._base_url()}/apps/{self.app_name}/{self.instance_id}"
            try:
                async with httpx.AsyncClient(timeout=2.0) as client:
                    await client.delete(url)
                logger.info("Deregistered '%s' from Eureka.", self.instance_id)
            except Exception as exc:
                logger.debug("Eureka deregistration skipped: %s", exc)
            finally:
                self._registered = False


eureka_client = EurekaServiceClient()
