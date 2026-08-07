# Backend ve repo kök yaması

Bu klasörün içeriğini `5g-yol-guvenligi` deposunun köküne, yolları koruyarak kopyalayın. `app1` mobil klasörü ayrıca repo kökündeki `app1/` yolunda bulunmalıdır.

Yama şunları birlikte sağlar:

- Mevcut `/api/v1/auth/start`, `/api/v1/session`, `/api/v1/qod/sessions`, `/api/v1/videos` ve `/api/v1/runs/*` yolları korunur.
- `feature/app` için `/api/auth/number-verification`, `/api/session`, `/api/qod/sessions`, `/api/uploads` ve `/api/ai/jobs/*` uyumluluk yolları eklenir.
- Mobil form POST isteği HTTP 302 ile Open Gateway'e gider; dönüş `trafikyz://auth/callback` olur.
- QoD cevabı `providerHttpStatus=201`, `duration` ve `qosProfile=teknofest2026` ile normalize edilir.
- Upload `video`, SHA-256, süre, Flow ID, Correlation ID ve `Idempotency-Key` değerlerini doğrular; aynı istek ikinci inference oluşturmaz.
- `/health`, `/api/build-info` ve `/api/v1/build-info` Docker repo digest durumunu bildirir. Digest doğrulanmadan hiçbir upload/inference başlatılmaz.
- Repo kökü workflow'u yalnız `feature/app` push'unda veya manuel tetiklemede canlı final APK üretir.

## Zorunlu dağıtım değerleri

1. Final AI imajını oluşturup registry'ye gönderin.
2. Gerçek repo digest'ini alın ve `FINAL_AI_IMAGE=name@sha256:<digest>` biçiminde sabitleyin.
3. Aynı tam referansı GitHub repository variable `TRAFIK_YZ_DOCKER_IMAGE_NAME`, digest'i de `TRAFIK_YZ_DOCKER_IMAGE_SHA256` olarak tanımlayın.
4. `TRAFIK_YZ_API_BASE` değerini `http://VM_IP:8080/api/v1` veya HTTPS eşdeğeri olarak tanımlayın.
5. `OPEN_GATEWAY_CALLBACK_URL` yarışma konsolunda `http://VM_IP:8080/api/auth/callback`; mobil callback `trafikyz://auth/callback` olmalıdır.

VM kontrolü:

```bash
curl http://127.0.0.1:8080/health
python -m pytest tests/test_final_backend_app.py tests/test_final_backend_gateway.py -q
```

`digestPinned` ve `digestVerified` alanlarının ikisi de `true` olmadan final APK upload düğmesi AI işini başlatmaz.
