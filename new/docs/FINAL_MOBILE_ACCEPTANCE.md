# Final Mobil Kabul Sözleşmesi

Bu belge release adayının kaynak, canlı VM ve fiziksel Galaxy S25 üzerinde nasıl
kabul edileceğini tanımlar. Kaynak değişiklikleri canlı servis veya fiziksel cihaz
kanıtı yerine geçmez.

## Kaynak kapsamı

| # | Kabul ölçütü | Uygulamadaki karşılığı |
|---:|---|---|
| 1 | Flutter ortamı, testler ve canlı backend | `build_release.ps1/.sh`; release öncesi `/health`, `flutter doctor`, analyze ve test zorunlu |
| 2 | Yedi açık durum | `FinalWorkflowMachine`: `unverified → verified → qod → recording → uploading → processing → done` |
| 3 | Backend + Open Gateway readiness | `/health`: `backendReachable`, `gatewayReachable`, `gatewayReady`, `ready` |
| 4 | E.164 + auth start | İstemci normalizasyonu ve `POST /api/v1/auth/start` |
| 5 | Harici tarayıcı + deep link ticket | `teknofest5g://auth/callback`; `POST /api/v1/auth/mobile/exchange` |
| 6 | NV başarısızsa kilit | QoD, HLS, paylaşım ve upload doğrulanmış oturum olmadan kapalı |
| 7 | QoD hatasında NV korunur | QoD aşaması fallback'e geçer; yalnız düşük varyant seçilebilir |
| 8 | Gerçek throughput | En düşük varyantın güncel gerçek HLS segmentinden ölçüm |
| 9 | Güvenli yüksek kalite | QoD başarılı ve ölçüm en yüksek varyantın bant genişliğinin en az %125'i |
| 10 | 300 saniye MP4 sınırı | Stream başlangıcından oynatılabilir MP4 doğrulamasına tek mutlak deadline |
| 11 | Lifebox paylaşımı | Android Sharesheet'e `video/mp4`; hedef seçimi fiziksel ekran kaydında görülür |
| 12 | Upload kilidi ve 202 | Upload sırasında düğme kapalı; yalnız HTTP 202 + dolu runId kabul edilir |
| 13 | Aynı runId sonucu | `Devam Ediyor...`, otomatik poll ve elle yenileme yalnız yüklemeden dönen runId için; global latest uç noktası yok |
| 14 | APK, SHA ve ekran kanıtı | Build betiği APK/SHA/manifest; cihaz betiği dört MP4 ve cihaz manifesti üretir |

## Release kapısı

```powershell
cd apps\final_mobile
.\scripts\build_release.ps1 -BackendUrl https://VM_ADRESI
```

Komutun başarısız olması release'i durdurur. Başarılı çıktıdaki
`release-manifest.json`, build sırasında kullanılan backend adresini ve canlı
readiness yanıtını içerir.

## Galaxy S25 kanıt kapısı

Lifebox kurulu, mobil verisi açık ve USB hata ayıklaması yetkilendirilmiş tek bir
Galaxy S25/S25+/S25 Ultra bağlanır:

```powershell
.\scripts\capture_s25_evidence.ps1 `
  -ApkPath .\deliverables\trafik-yz-final-release.apk
```

Betik cihaz modelini doğrular, APK'yi kurar ve aşağıdaki kanıtları toplar:

1. `01-nv-qod-hls.mp4`: readiness, NV, deep link, 300 saniye QoD, throughput ve HLS.
2. `02-mp4-lifebox.mp4`: kayıt başlangıcı, oynatılabilir MP4, Sharesheet ve Lifebox seçimi.
3. `03-upload-processing.mp4`: upload kilidi, HTTP 202 + runId ve `Devam Ediyor...`.
4. `04-same-run-results.mp4`: aynı runId yenilemesi, `DONE` ve `results.json`.

`device-evidence-manifest.json`, cihaz modeli/build fingerprint'i ile APK ve tüm
ekran kayıtlarının SHA-256 değerlerini saklar. Telefon numarası, erişim belirteci
ve Open Gateway sırrı manifestte yer almaz.
