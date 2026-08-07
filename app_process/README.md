# Trafik YZ final v4.0.0 teslimi

Bu paket iki parçayı birlikte içerir:

- `app1/`: Android-only Expo/React Native uygulaması ve native Kotlin modülü.
- `backend_patch/`: Mevcut `5g-yol-guvenligi` deposunun köküne uygulanacak FastAPI, test, ortam örneği ve GitHub Actions dosyaları.

## Depoya yerleştirme

1. `backend_patch/` içindeki yolları koruyarak içeriği hedef GitHub deposunun köküne kopyalayın.
2. `app1/` klasörünü hedef deponun kökündeki `app1/` olarak yerleştirin.
3. Backend ortamında `backend_patch/services/final_backend/final-backend.env.example` içindeki gerçek Open Gateway ve VM değerlerini tanımlayın.
4. Docker imajını registry'ye gönderin; gerçek repo digest'ini `FINAL_AI_IMAGE=name@sha256:<digest>` olarak sabitleyin.
5. GitHub repository variable'larını `TRAFIK_YZ_API_BASE`, `TRAFIK_YZ_DOCKER_IMAGE_NAME`, `TRAFIK_YZ_DOCKER_IMAGE_SHA256` ve gerekiyorsa `TRAFIK_YZ_HLS_URL` olarak tanımlayın.

Workflow yalnız `feature/app` dalına push veya manuel tetikleme ile canlı APK üretir. Eksik API adresi, `latest`/tag tabanlı Docker referansı veya uyuşmayan digest varsa build başlamadan durur.

## Windows PowerShell ile final APK

Android Studio/SDK, Java 17 ve Node.js 20.19.4+ kurulu bir bilgisayarda:

```powershell
.\FINAL_APK_URET.ps1 `
  -ApiBase 'https://GERCEK_VM_ADRESI/api/v1' `
  -DockerImage 'teknofest-2026/5g-yol-guvenligi@sha256:GERCEK_64_HEX_DIGEST' `
  -DockerSha256 'sha256:GERCEK_64_HEX_DIGEST'
```

Çıktı `app1/dist/trafik-yz-final-release.apk` olur. Betik gerçek değerleri zorunlu tutar; örnek, yerel veya digest ile sabitlenmemiş yapılandırmayı final APK'ya dönüştürmez.

## Doğrulama

```powershell
Set-Location .\app1
npm ci
npm run check
npm run android:prebuild
```

Backend testleri hedef repo kökünde:

```powershell
$env:PYTHONPATH = 'src'
python -m pytest tests/test_final_backend_app.py tests/test_final_backend_gateway.py -q
```

Fiziksel Galaxy S25 + SIM final kapısı:

```powershell
Set-Location .\app1
npm run android:s25:qualify -- dist/trafik-yz-final-release.apk
```

Üç kayıt tamamlanmalı; en az biri uygulama arka plandayken çalışmalıdır. Her kayıtta tam 1920×1080 veya onaylı fallback 426×240, 113,92 saniye, ses izi, A/V farkı en fazla 0,5 saniye ve toplam cihaz süresi en fazla 300 saniye doğrulanır.

14 maddelik ayrıntılı kabul matrisi `app1/docs/FINAL_V4_ACCEPTANCE.md` dosyasındadır.
