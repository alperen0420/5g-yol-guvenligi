# NV · QoD · HLS v3.2 Kabul Özeti

Bu sürümde final mobil akışının aşağıdaki kapıları uygulanmıştır.

| Gereksinim | Uygulanan davranış |
|---|---|
| API ve yetkilendirme | Number Verification başlangıcı `/api/v1/auth/start`, callback bileti değişimi `/api/v1/auth/mobile/exchange`; oturum, QoD, upload ve AI kaynakları `/api/v1/...`. NV sonrası kısa ömürlü mobil token Bearer olarak bellekte tutulur ve kalıcı depoya yazılmaz. |
| `prompt=none` | `EXPO_PUBLIC_NV_PROMPT_NONE=true` olduğunda NV başlangıç formuna eklenir; varsayılan kapalıdır. |
| Süresi dolan token | İlk QoD `401` yanıtında token silinir, NV otomatik yenilenir ve QoD yalnız bir kez tekrarlanır. İkinci `401` hata olarak kalır. Yönlendirmeli NV dönüşü uygulama yeniden açıldığında devam eder. |
| QoD kabulü | `providerHttpStatus=201`, `qosStatus=REQUESTED` veya `AVAILABLE`, `qosProfile=teknofest2026`, session ID ve istenen süreyle aynı duration birlikte zorunludur. |
| QoD hata yolu | HLS ve kayıt kilitli kalır. Yalnız kullanıcının “QoD olmadan düşük kaliteyle devam et” onayı fallback'i açar. |
| HLS kalite seçimi | Başarıda tam `RESOLUTION=1920x1080`; onaylı fallback'te tam `RESOLUTION=426x240`. Hedef yoksa başka çözünürlük seçilmez. |
| Tek medya kaynağı | Native resolver'ın döndürdüğü aynı varyant URL'si oynatıcıya ve kayda verilir; kayıt katmanı URL'yi master listeye karşı yeniden doğrular. |
| Süre | QoD isteği ve kayıt tek süre kaynağını kullanır; final varsayılanı 60 saniyedir. Backend duration farklıysa QoD reddedilir, MP4 tolerans dışındaysa kayıt reddedilir. |
| Galaxy S25 ağı | Canlı akış varsayılan mobil veri SIM'ine bağlanır. Varsayılan politikada Wi-Fi açıkken NV başlamaz; SIM/hücresel ağ yoksa açık hata üretilir. |
| Release profili | `npm run android:release` varsayılan olarak `live` çalışır ve `/api/v1` ile biten erişilebilir backend adresi ister. Simülasyon yalnız açık `android:release:prototype` komutundadır. |

## Otomatik kontroller

`npm run check` Number Verification kapısını, 401 sonrası tek tekrar sınırını, yeniden açılışta devamı, iki QoD başarı durumunu, açık fallback onayını, tam çözünürlükleri, oynatıcı–kayıt URL eşitliğini, 60 saniye eşleşmesini ve native kaynak sözleşmesini kapsar.

Kaynak testleri fiziksel kanıtın yerine geçmez. Son kabul; takımın imzalı APK'sı, gerçek Galaxy S25, final SIM'i, canlı backend/Open Gateway, gerçek HLS ve Lifebox ile `docs/SAMSUNG_S25_SIM_KURULUM.md` ve `docs/FINAL_CANLI_DEMO_PROVASI.md` adımlarına göre yapılmalıdır.
