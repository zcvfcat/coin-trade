# 바이낸스 펀딩비 기반 숏 진입 봇(예제)

바이낸스(USDT-M 선물)에서 **펀딩비(funding rate) 조건**으로 **시장가 숏 포지션**을 진입하는 최소 예제입니다.

## 주의

- 기본값은 **DRY_RUN=1(주문 안 함)** 입니다. 실제 주문을 내려면 `DRY_RUN=0`으로 바꾸세요.
- 상품별 최소 주문 단위/증분이 다릅니다. `BINANCE_QUANTITY`가 유효하지 않으면 주문이 거절됩니다.
- 주문 전에 `BINANCE_LEVERAGE`로 레버리지를 설정합니다(요구사항이면 `1`로 유지).
- 이 예제는 “펀딩비 조건 충족 시 1회 진입”만 수행합니다(청산/손절/익절/분할/재진입 로직 없음).

## 설치

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 설정

```bash
cp .env.example .env
```

`.env`를 열어서 아래 값을 채우세요.

- `BINANCE_API_KEY`, `BINANCE_API_SECRET`

## 실행

```bash
python binance_funding_short.py
```

## 동작

- `/fapi/v1/premiumIndex`에서 `lastFundingRate`로 펀딩비 조회
- `ENTRY_MODE`에 따라 임계값(`threshold`) 또는 레벨 통과(`cross`) 조건으로 숏 진입 시도
- `DRY_RUN=1`이면 조건이 맞아도 주문 없이 종료
- `SKIP_IF_ALREADY_SHORT=1`이면 `/fapi/v2/positionRisk`로 숏 보유 여부 확인 후 중복 진입 방지
- `/fapi/v1/order`로 시장가 숏 주문 전송

