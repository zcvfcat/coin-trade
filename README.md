# OKX 펀딩비 기반 숏 진입 봇(예제)

OKX 무기한 선물(스왑)에서 **펀딩비(funding rate)가 -2% 이하(기본값: \(-0.02\))**일 때 **시장가 숏 포지션**을 진입하는 최소 예제입니다.

## 주의

- 실매매는 손실 위험이 큽니다. 기본 설정은 **모의거래(데모)** 입니다.
- 기본값은 **DRY_RUN=1(주문 안 함)** 입니다. 실제 주문을 내려면 `DRY_RUN=0`으로 바꾸세요.
- 상품별 최소 주문 단위/증분이 다릅니다. `OKX_SIZE`가 유효하지 않으면 주문이 거절됩니다.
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

- `OKX_API_KEY`
- `OKX_API_SECRET`
- `OKX_API_PASSPHRASE`

## 실행

```bash
python okx_funding_short.py
```

## 동작

- `GET /api/v5/public/funding-rate?instId=...` 로 펀딩비 조회
- 펀딩비가 `FUNDING_RATE_THRESHOLD` 이하이면(더 음수이면) 숏 진입 시도
- `DRY_RUN=1`이면 조건이 맞아도 주문 없이 종료
- `SKIP_IF_ALREADY_SHORT=1`이면 `GET /api/v5/account/positions`로 숏 보유 여부 확인 후 중복 진입 방지
- `POST /api/v5/trade/order`로 시장가 숏 주문 전송

