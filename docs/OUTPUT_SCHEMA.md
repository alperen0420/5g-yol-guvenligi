# Resmi Çıktı Şeması

Ana giriş noktası tek bir video için `/app/data/output/results.json` dosyasını üretir. Dosya UTF-8 kodlamalı JSON nesnesidir.

```json
{
  "video_id": "video.mp4",
  "arac_bilgisi": {
    "tip": "suv",
    "plaka": "34ABC123",
    "renk": "siyah",
    "confidence_score": 0.89
  },
  "tespitler": [
    {
      "zaman_saniye": 4.2,
      "kategori": "sofor_eylemi",
      "etiket": "telefonla_konusma",
      "confidence_score": 0.91
    }
  ]
}
```

## `video_id`

Girdi video dosyasının adıdır.

## `arac_bilgisi`

| Alan | Tür | Geçerli değerler |
| --- | --- | --- |
| `tip` | string | `sedan`, `suv`, `hatchback`, `pickup`, `minibus`, `panelvan`, `kamyon` |
| `plaka` | string | Geçerli plaka okunamadığında boş string |
| `renk` | string | `beyaz`, `siyah`, `gri`, `kirmizi`, `mavi`, `sari`, `yesil`, `turuncu`, `kahverengi` |
| `confidence_score` | number | 0.0-1.0 aralığında birleşik araç bilgisi güven skoru |

## `tespitler`

Her kayıt aşağıdaki alanları içerir:

| Alan | Tür | Açıklama |
| --- | --- | --- |
| `zaman_saniye` | number | Videonun başlangıcından itibaren saniye cinsinden zaman |
| `kategori` | string | `sofor_eylemi`, `nesneler` veya `yolcular` |
| `etiket` | string | Kategoriye ait geçerli etiket |
| `confidence_score` | number | 0.0-1.0 aralığında tespit güven skoru |

### Sürücü eylemleri

`arkaya_bakma`, `esneme`, `sigara_icme`, `su_icme`, `telefonla_konusma`, `slalom`, `etrafa_bakinma`, `emniyet_kemeri_ihlali`

### Nesneler

`teknocan`, `bilgisayar`

### Yolcular

`arka_koltuk_1`, `arka_koltuk_2`, `on_koltuk`

Arka koltuk yönleri araç koordinatına göredir. Aracı önden gören kamerada görüntünün
solu aracın sağına, görüntünün sağı aracın soluna karşılık gelecek biçimde dönüştürülür.

Olaylar aynı etiket için zamansal olarak birleştirilir; böylece ardışık karelerdeki aynı gözlem tekrarlı JSON kaydına dönüşmez. Şema `src/pipeline/delivery/teknofest_results.py` tarafından doğrulanır.
