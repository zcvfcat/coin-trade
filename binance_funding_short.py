import hashlib
import hmac
import json
import os
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

import requests
from dotenv import load_dotenv
from requests import RequestException


@dataclass(frozen=True)
class BinanceConfig:
    base_url: str
    api_key: str
    api_secret: str
    symbol: str
    quantity: str
    leverage: int
    recv_window: int
    funding_rate_threshold: float
    funding_rate_cross_from: float
    funding_rate_cross_to: float
    entry_mode: str  # threshold|cross
    skip_if_already_short: bool
    dry_run: bool
    state_file: str


def _env_bool(name: str, default: bool = False) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "y", "on")


def load_config() -> BinanceConfig:
    load_dotenv()
    base_url = os.getenv("BINANCE_BASE_URL", "https://fapi.binance.com").rstrip("/")
    api_key = os.getenv("BINANCE_API_KEY", "").strip()
    api_secret = os.getenv("BINANCE_API_SECRET", "").strip()
    symbol = os.getenv("BINANCE_SYMBOL", "BTCUSDT").strip().upper()
    quantity = os.getenv("BINANCE_QUANTITY", "0.001").strip()
    leverage = int(os.getenv("BINANCE_LEVERAGE", "1"))
    recv_window = int(os.getenv("BINANCE_RECV_WINDOW", "5000"))

    funding_rate_threshold = float(os.getenv("FUNDING_RATE_THRESHOLD", "-0.02"))
    funding_rate_cross_from = float(os.getenv("FUNDING_RATE_CROSS_FROM", "-0.02"))
    funding_rate_cross_to = float(os.getenv("FUNDING_RATE_CROSS_TO", "-0.0197"))
    entry_mode = os.getenv("ENTRY_MODE", "cross").strip().lower()

    skip_if_already_short = _env_bool("SKIP_IF_ALREADY_SHORT", default=True)
    dry_run = _env_bool("DRY_RUN", default=True)
    state_file = os.getenv("STATE_FILE", ".funding_state.json")

    placeholders = {"your_api_key", "your_api_secret"}
    if api_key in placeholders:
        api_key = ""
    if api_secret in placeholders:
        api_secret = ""

    return BinanceConfig(
        base_url=base_url,
        api_key=api_key,
        api_secret=api_secret,
        symbol=symbol,
        quantity=quantity,
        leverage=leverage,
        recv_window=recv_window,
        funding_rate_threshold=funding_rate_threshold,
        funding_rate_cross_from=funding_rate_cross_from,
        funding_rate_cross_to=funding_rate_cross_to,
        entry_mode=entry_mode,
        skip_if_already_short=skip_if_already_short,
        dry_run=dry_run,
        state_file=state_file,
    )


def _load_state(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return data
    except FileNotFoundError:
        return {}
    except Exception:
        return {}
    return {}


def _save_state(path: str, state: Dict[str, Any]) -> None:
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    os.replace(tmp, path)


def _should_enter(cfg: BinanceConfig, funding_rate: float, prev_funding_rate: Optional[float]) -> Tuple[bool, str]:
    if cfg.entry_mode == "threshold":
        if funding_rate <= cfg.funding_rate_threshold:
            return True, f"threshold: {funding_rate} <= {cfg.funding_rate_threshold}"
        return False, f"threshold: {funding_rate} > {cfg.funding_rate_threshold}"

    if cfg.entry_mode == "cross":
        if prev_funding_rate is None:
            return False, "cross: 이전 펀딩비가 없어(첫 실행) 진입 판단 보류"

        # 요구사항 해석: 이전이 -2% 이하(더 음수)였다가 현재가 -1.97% 이상(덜 음수)로 올라오면 트리거
        crossed = (prev_funding_rate <= cfg.funding_rate_cross_from) and (funding_rate >= cfg.funding_rate_cross_to)
        if crossed:
            return (
                True,
                f"cross: prev({prev_funding_rate}) <= {cfg.funding_rate_cross_from} and now({funding_rate}) >= {cfg.funding_rate_cross_to}",
            )
        return (
            False,
            f"cross: 미통과 prev={prev_funding_rate}, now={funding_rate}, from={cfg.funding_rate_cross_from}, to={cfg.funding_rate_cross_to}",
        )

    raise RuntimeError(f"ENTRY_MODE 값이 올바르지 않습니다: {cfg.entry_mode} (threshold|cross)")


class BinanceFuturesClient:
    def __init__(self, cfg: BinanceConfig, timeout_s: int = 10):
        self.cfg = cfg
        self.timeout_s = timeout_s

    def _sign_query(self, query: str) -> str:
        mac = hmac.new(self.cfg.api_secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256)
        return mac.hexdigest()

    def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        signed: bool = False,
    ) -> Dict[str, Any]:
        url = f"{self.cfg.base_url}{path}"
        params = {} if params is None else dict(params)
        headers: Dict[str, str] = {}

        if signed:
            if not self.cfg.api_key or not self.cfg.api_secret:
                raise RuntimeError("주문/포지션 조회를 위해 BINANCE_API_KEY/BINANCE_API_SECRET이 필요합니다.")
            params["timestamp"] = int(time.time() * 1000)
            params["recvWindow"] = self.cfg.recv_window
            query = urllib.parse.urlencode(params, doseq=True)
            params["signature"] = self._sign_query(query)
            headers["X-MBX-APIKEY"] = self.cfg.api_key

        last_exc: Optional[Exception] = None
        for attempt in range(1, 4):
            try:
                resp = requests.request(
                    method=method,
                    url=url,
                    params=params,
                    timeout=self.timeout_s,
                    headers=headers,
                )
                break
            except RequestException as e:
                last_exc = e
                if attempt >= 3:
                    raise RuntimeError(f"Binance 연결 실패(재시도 {attempt}회): path={path}, err={e}")
                time.sleep(0.6 * attempt)
        else:
            raise RuntimeError(f"Binance 요청 실패: {last_exc}")

        try:
            data = resp.json()
        except Exception:
            raise RuntimeError(f"Binance 응답이 JSON이 아님: status={resp.status_code}, text={resp.text[:300]}")

        if resp.status_code >= 400:
            raise RuntimeError(f"Binance HTTP 에러: status={resp.status_code}, body={data}")

        return data

    def get_current_funding_rate(self, symbol: str) -> Tuple[float, Dict[str, Any]]:
        # USDT-M 선물: premiumIndex에서 lastFundingRate 제공
        data = self._request("GET", "/fapi/v1/premiumIndex", params={"symbol": symbol}, signed=False)
        fr_str = data.get("lastFundingRate")
        if fr_str is None:
            raise RuntimeError(f"lastFundingRate 필드가 없음: {data}")
        return float(fr_str), data

    def get_position_amt(self, symbol: str) -> float:
        # positionAmt < 0 이면 숏(원웨이 기준). 헤지 모드는 별도 처리 필요.
        items = self._request("GET", "/fapi/v2/positionRisk", params={"symbol": symbol}, signed=True)
        if not isinstance(items, list) or not items:
            raise RuntimeError(f"positionRisk 응답 형식이 예상과 다름: {items}")
        try:
            return float(items[0].get("positionAmt", "0"))
        except Exception:
            raise RuntimeError(f"positionAmt 파싱 실패: {items[0]}")

    def place_market_short(self, symbol: str, quantity: str) -> Dict[str, Any]:
        # 숏: SELL MARKET (원웨이 모드 기준)
        return self._request(
            "POST",
            "/fapi/v1/order",
            params={
                "symbol": symbol,
                "side": "SELL",
                "type": "MARKET",
                "quantity": quantity,
            },
            signed=True,
        )

    def set_leverage(self, symbol: str, leverage: int) -> Dict[str, Any]:
        if leverage < 1:
            raise RuntimeError(f"BINANCE_LEVERAGE는 1 이상이어야 합니다: {leverage}")
        return self._request(
            "POST",
            "/fapi/v1/leverage",
            params={
                "symbol": symbol,
                "leverage": leverage,
            },
            signed=True,
        )


def main() -> None:
    cfg = load_config()
    client = BinanceFuturesClient(cfg)

    funding_rate, raw = client.get_current_funding_rate(cfg.symbol)

    state = _load_state(cfg.state_file)
    prev = None
    try:
        prev = float(state.get("lastFundingRate")) if state.get("lastFundingRate") is not None else None
    except Exception:
        prev = None
    try:
        prev_symbol = state.get("symbol")
        if prev_symbol and prev_symbol != cfg.symbol:
            prev = None
    except Exception:
        prev = None

    print(
        json.dumps(
            {
                "symbol": cfg.symbol,
                "fundingRate": funding_rate,
                "prevFundingRate": prev,
                "nextFundingTime": raw.get("nextFundingTime"),
                "entryMode": cfg.entry_mode,
                "threshold": cfg.funding_rate_threshold,
                "crossFrom": cfg.funding_rate_cross_from,
                "crossTo": cfg.funding_rate_cross_to,
                "leverage": cfg.leverage,
                "dryRun": cfg.dry_run,
            },
            ensure_ascii=False,
        )
    )

    should_enter, reason = _should_enter(cfg, funding_rate, prev)
    print(f"진입판정: {reason}")

    _save_state(
        cfg.state_file,
        {
            "symbol": cfg.symbol,
            "lastFundingRate": funding_rate,
            "updatedAtMs": int(time.time() * 1000),
        },
    )

    if not should_enter:
        print("조건 미충족: 숏 진입 안 함")
        return

    if cfg.dry_run:
        print("DRY_RUN=1 이라서 주문 없이 종료(조건은 충족)")
        return

    if not cfg.api_key or not cfg.api_secret:
        raise RuntimeError("주문을 위해 BINANCE_API_KEY/BINANCE_API_SECRET이 필요합니다. .env를 설정하세요.")

    if cfg.skip_if_already_short:
        pos_amt = client.get_position_amt(cfg.symbol)
        if pos_amt < 0:
            print(f"이미 숏 포지션 보유(positionAmt={pos_amt})라서 주문 스킵")
            return

    lev_resp = client.set_leverage(cfg.symbol, cfg.leverage)
    print(json.dumps({"setLeverage": lev_resp}, ensure_ascii=False))

    order_resp = client.place_market_short(cfg.symbol, cfg.quantity)
    print(json.dumps(order_resp, ensure_ascii=False))
    print("숏 시장가 주문 요청 완료")


if __name__ == "__main__":
    main()

