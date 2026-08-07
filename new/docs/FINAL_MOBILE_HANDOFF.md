# Final Mobil Devir Notu

## Kaynak temeli

- Kaynak: `alperen0420/5g-yol-guvenligi`
- Dal: `feature/app`
- Başlangıç commit'i: `546b1a7ebe78fa9440b040161eb68faabc04295a`
- Bu teslim hazırlanırken uzak depoya push, commit veya PR yapılmadı.

## Tamamlanan değişiklikler

- Yedi aşamalı açık mobil durum makinesi ve NV/QoD kapıları
- Canlı Open Gateway readiness alanları içeren `/health`
- E.164 doğrulama, harici Authorization Code akışı ve tek kullanımlık mobil ticket
- 300 saniyelik QoD, başarısızlıkta NV'yi koruyan düşük kalite fallback'i
- Gerçek HLS segmentinden throughput ölçümü ve güvenli varyant seçimi
- Stream başlangıcından oynatılabilir MP4'e 300 saniyelik mutlak deadline
- Android Sharesheet üzerinden `video/mp4` paylaşımı
- Yalnız HTTP 202 + dolu runId kabul eden upload ve aynı runId sonuç takibi
- Global latest endpoint/istemci kullanımının kaldırılması
- Release APK, SHA-256, readiness manifesti ve Galaxy S25 kanıt betikleri

## Bu çalışma alanında çalıştırılan doğrulamalar

- Final backend uygulama ve Open Gateway sözleşme testleri: `10 passed`
- Python bytecode derleme kontrolü: başarılı
- Final mobil kaynak sözleşmesi: `10 passed`
- Bash release betiği sözdizimi: başarılı
- İki PowerShell betiği tree-sitter sözdizimi: başarılı
- `git diff --check`: başarılı

## Canlı release için gereken dış girdiler

Bu çalışma alanında Flutter SDK, canlı `FINAL_BACKEND_URL`, ADB ve fiziksel Galaxy
S25 yoktur. Bu nedenle burada üretilmiş bir APK veya cihaz ekran kaydı teslim
kanıtı değildir. Gerçek release ve kanıt şu sırayla üretilir:

```powershell
cd apps\final_mobile
.\scripts\build_release.ps1 -BackendUrl https://VM_ADRESI
.\scripts\capture_s25_evidence.ps1 `
  -ApkPath .\deliverables\trafik-yz-final-release.apk
```

İlk komut canlı `/health` hazır değilse, Flutter analizi/testleri geçmezse veya
APK oluşmazsa durur. İkinci komut yalnız Galaxy S25 ailesini kabul eder; APK ve
dört ekran kaydı için SHA-256 içeren cihaz manifestini üretir.
