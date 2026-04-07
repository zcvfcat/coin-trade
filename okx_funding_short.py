import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

import requests
from requests import RequestException
from dotenv import load_dotenv


@dataclass(frozen=True)
class OkxConfig:
    base_url: str
    api_key: str
    api_secret: str
    passphrase: str
    simulated: bool
    inst_id: str
    td_mode: str
    size: str
    funding_rate_threshold: float
    skip_if_already_short: bool
    dry_run: bool


class OkxClient:
    def __init__(self, cfg: OkxConfig, timeout_s: int = 10):
        self.cfg = cfg
        self.timeout_s = timeout_s

    def _timestamp(self) -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())

    def _sign(self, timestamp: str, method: str, path: str, body: str) -> str:
        prehash = f"{timestamp}{method.upper()}{path}{body}"
        mac = hmac.new(self.cfg.api_secret.encode("utf-8"), prehash.encode("utf-8"), hashlib.sha256)
        return base64.b64encode(mac.digest()).decode("utf-8")

    def _headers(self, timestamp: str, sign: str) -> Dict[str, str]:
        if not self.cfg.api_key or not self.cfg.api_secret or not self.cfg.passphrase:
            raise RuntimeError("인증이 필요한 호출인데 OKX API 키/시크릿/패스프레이즈가 비어있습니다. .env를 설정하세요.")
        headers = {
            "OK-ACCESS-KEY": self.cfg.api_key,
            "OK-ACCESS-SIGN": sign,
            "OK-ACCESS-TIMESTAMP": timestamp,
            "OK-ACCESS-PASSPHRASE": self.cfg.passphrase,
            "Content-Type": "application/json",
        }
        if self.cfg.simulated:
            headers["x-simulated-trading"] = "1"
        return headers

    def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, str]] = None,
        body_obj: Optional[Dict[str, Any]] = None,
        auth: bool = False,
    ) -> Dict[str, Any]:
        url = f"{self.cfg.base_url}{path}"
        body = "" if body_obj is None else json.dumps(body_obj, separators=(",", ":"))

        headers = {}
        if auth:
            ts = self._timestamp()
            sign = self._sign(ts, method, path, body)
            headers = self._headers(ts, sign)

        last_exc: Optional[Exception] = None
        for attempt in range(1, 4):
            try:
                resp = requests.request(
                    method=method,
                    url=url,
                    params=params,
                    data=body if body_obj is not None else None,
                    headers=headers,
                    timeout=self.timeout_s,
                )
                break
            except RequestException as e:
                last_exc = e
                if attempt >= 3:
                    raise RuntimeError(
                        f"OKX 연결 실패(재시도 {attempt}회). "
                        f"네트워크/방화벽/OKX 접속 차단 가능. base_url={self.cfg.base_url}, path={path}, err={e}"
                    )
                time.sleep(0.6 * attempt)
        else:
            raise RuntimeError(f"OKX 요청 실패: {last_exc}")

        try:
            data = resp.json()
        except Exception:
            raise RuntimeError(f"OKX 응답이 JSON이 아님: status={resp.status_code}, text={resp.text[:300]}")

        if resp.status_code >= 400:
            raise RuntimeError(f"OKX HTTP 에러: status={resp.status_code}, body={data}")

        if isinstance(data, dict) and data.get("code") not in (None, "0"):
            raise RuntimeError(f"OKX API 에러: code={data.get('code')}, msg={data.get('msg')}, body={data}")

        return data

    def get_funding_rate(self, inst_id: str) -> Tuple[float, Dict[str, Any]]:
        data = self._request(
            method="GET",
            path="/api/v5/public/funding-rate",
            params={"instId": inst_id},
            auth=False,
        )
        items = data.get("data") or []
        if not items:
            raise RuntimeError(f"펀딩비 데이터가 비어있음: {data}")
        fr_str = items[0].get("fundingRate")
        if fr_str is None:
            raise RuntimeError(f"fundingRate 필드가 없음: {items[0]}")
        return float(fr_str), items[0]

    def get_position_short_size(self, inst_id: str) -> float:
        data = self._request(
            method="GET",
            path="/api/v5/account/positions",
            params={"instId": inst_id},
            auth=True,
        )
        items = data.get("data") or []
        short_pos = 0.0
        for it in items:
            # OKX는 posSide(롱/숏) 또는 "net" 포지션이 있을 수 있음
            pos_side = it.get("posSide")
            pos = it.get("pos")
            if pos is None:
                continue
            try:
                pos_f = float(pos)
            except Exception:
                continue

            if pos_side == "short":
                short_pos += pos_f
        return short_pos

    def place_market_short(self, inst_id: str, td_mode: str, size: str) -> Dict[str, Any]:
        # OKX 선물(스왑) 숏: side=sell, posSide=short
        body = {
            "instId": inst_id,
            "tdMode": td_mode,
            "side": "sell",
            "ordType": "market",
            "sz": size,
            "posSide": "short",
        }
        return self._request(
            method="POST",
            path="/api/v5/trade/order",
            body_obj=body,
            auth=True,
        )


def _env_bool(name: str, default: bool = False) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "y", "on")


def load_config() -> OkxConfig:
    load_dotenv()
    base_url = os.getenv("OKX_BASE_URL", "https://www.okx.com").rstrip("/")
    api_key = os.getenv("OKX_API_KEY", "")
    api_secret = os.getenv("OKX_API_SECRET", "")
    passphrase = os.getenv("OKX_API_PASSPHRASE", "")
    simulated = _env_bool("OKX_X_SIMULATED_TRADING", default=True)
    inst_id = os.getenv("OKX_INST_ID", "BTC-USDT-SWAP")
    td_mode = os.getenv("OKX_TD_MODE", "cross")
    size = os.getenv("OKX_SIZE", "1")
    funding_rate_threshold = float(os.getenv("FUNDING_RATE_THRESHOLD", "-0.02"))
    skip_if_already_short = _env_bool("SKIP_IF_ALREADY_SHORT", default=True)
    dry_run = _env_bool("DRY_RUN", default=True)

    placeholders = {"your_api_key", "your_api_secret", "your_passphrase"}
    if api_key.strip() in placeholders:
        api_key = ""
    if api_secret.strip() in placeholders:
        api_secret = ""
    if passphrase.strip() in placeholders:
        passphrase = ""

    return OkxConfig(
        base_url=base_url,
        api_key=api_key,
        api_secret=api_secret,
        passphrase=passphrase,
        simulated=simulated,
        inst_id=inst_id,
        td_mode=td_mode,
        size=size,
        funding_rate_threshold=funding_rate_threshold,
        skip_if_already_short=skip_if_already_short,
        dry_run=dry_run,
    )


def main() -> None:
    cfg = load_config()
    okx = OkxClient(cfg)

    funding_rate, raw = okx.get_funding_rate(cfg.inst_id)
    print(
        json.dumps(
            {
                "instId": cfg.inst_id,
                "fundingRate": funding_rate,
                "nextFundingTime": raw.get("nextFundingTime"),
                "threshold": cfg.funding_rate_threshold,
            },
            ensure_ascii=False,
        )
    )

    if funding_rate > cfg.funding_rate_threshold:
        print("조건 미충족: 펀딩비가 임계값보다 높아서(덜 음수/양수) 숏 진입 안 함")
        return

    if cfg.dry_run:
        print("DRY_RUN=1 이라서 주문 없이 종료(조건은 충족)")
        return

    if not cfg.api_key or not cfg.api_secret or not cfg.passphrase:
        raise RuntimeError("주문을 위해 OKX API 키/시크릿/패스프레이즈가 필요합니다. .env를 설정하세요.")

    if cfg.skip_if_already_short:
        short_pos = okx.get_position_short_size(cfg.inst_id)
        if short_pos > 0:
            print(f"이미 숏 포지션 보유(pos={short_pos})라서 주문 스킵")
            return

    order_resp = okx.place_market_short(cfg.inst_id, cfg.td_mode, cfg.size)
    print(json.dumps(order_resp, ensure_ascii=False))
    print("숏 시장가 주문 요청 완료")


if __name__ == "__main__":
    main()

