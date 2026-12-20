# ThermalScope — Geliştirme ve Ajan Çalışma Kuralları

## 1. Zorunlu Çalışma Akışı: Önce Değerlendirme ve Öneriler
Yeni bir özellik, arayüz değişikliği veya mimari geliştirme talep edildiğinde **doğrudan kod yazmaya geçme** (kullanıcı açıkça "doğrudan uygula / kodla" demediği sürece):

1. **Mevcut Kodu İncele:** İlgili modülleri salt-okunur inceleyip talebin mevcut etkileşimlerle (fare/kısayol, zoom/pan, hizalama, ölçüm araçları, kamera güç yönetimi, config kalıcılığı) nasıl kesiştiğini çıkar.
2. **Teknik Değerlendirme Sun:**
   - Hangi dosyaların/katmanların etkileneceğini,
   - Olası çakışma veya kenar durumlarını (ör. `SPLIT_SCREEN` / `PIP` / `OVERLAY` farkları, fare sürükleme çakışmaları),
   - Önerilen temiz mimariyi özetle.
3. **Daha İleri Seviye Öneriler Bildir:** İstekte açıkça yazmasa bile kullanıcı deneyimini, ergonomiyi veya ölçüm doğruluğunu artıracak pratik ileri seviye fikirleri seçenek olarak sun.
4. **Onay Al ve Uygula:** Kullanıcı onayladıktan sonra kodlamaya geç; ortak mantıkları tek yardımcıya topla, birim/entegrasyon testlerini ekle, `pytest` ile doğrula ve kullanıcıya yönelik bir değişiklik varsa `.exe` derlemesini güncelle.

---

## 2. Proje Yapısı
- **Giriş & Başlatma:** `main.py`, `start_desktop.ps1`, `start_desktop.bat`, `build_exe.ps1`, `install_kiosk.ps1`
- **`core/`:**
  - `compositor.py` — Çoklu görüntüleme modları (`SPLIT_SCREEN`, `OVERLAY`, `PIP`, `MICROSCOPE_ONLY`, `THERMAL_ONLY`, `SPLIT_FREEZE`), bağımsız kamera zoom/pan, en-boy oranı (`fit`/`fill`/`stretch`), MSX, bölgeye kırpılmış world-anchored milimetrik ızgara, hedef artısı ve termal alarm.
  - `calibration.py` — `ThermalAligner` (5-DOF affine + 4 nokta homografi) ve `MetricRuler`.
  - `capture_threads.py` — `MicroscopeThread` (4K DirectShow + UVC/anti-flicker) ve `ThermalThread` (InfiRay P2 Pro `0BDA:5830` MSMF Y16 radyometrik akış).
  - `thermal_parser.py` — Y16 sıcaklık dönüşümü, renk paletleri, izoterm, ROI istatistikleri.
  - `config_manager.py` — `config.json` veri modelleri (`AppConfig`, `CameraConfig`, `ThermalConfig`, `ComponentLensConfig`).
  - `camera_discovery.py`, `demo_simulator.py`, `media_recorder.py`
- **`services/`:**
  - `component_lens_service.py`, `component_db.py`, `component_decoders.py`, `package_catalog.py`
  - `vision_client.py` — Yalnızca Google Gemini OpenAI uyumlu uç nokta (`https://generativelanguage.googleapis.com/v1beta/openai`).
  - `elektro_client.py` — Elektro `WifiSyncServer` köprüsü (`x-elektro-token` + `elektro-pair:...` desteği).
  - `local_api_server.py`
- **`ui/`:**
  - `main_window.py`, `viewport_widget.py`, `control_panel.py`, `component_lens_panel.py`, `component_learn_dialog.py`, `component_lens_settings_dialog.py`, `elektro_quick_add_dialog.py`, `pinout_widget.py`, `thermal_curve_widget.py`, `sparkline_widget.py`, `report_dialog.py`, `theme.py`
- **`utils/`:** `paths.py`, `pdf_report.py`, `uvc_control.py`, `win_tray.py`, `single_instance.py`, `system_power.py`

---

## 3. Doğrulama ve Derleme Komutları
- **Test Paketi:** `.\.venv\Scripts\python.exe -m pytest -q`
- **EXE Derleme:** `.\build_exe.ps1` → `dist\ThermalScope.exe` (Kiosk paketi: `.\build_exe.ps1 -Kiosk`)
- **Masaüstü Çalıştırma:** `.\start_desktop.ps1` (veya derlenmiş EXE ile `.\start_desktop.ps1 -Exe`)

---

## 4. İletişim ve Kalite İlkeleri
- Yanıtlar Türkçe ve kısa-öz olmalı; bahsedilen dosya ve semboller gerçek gözleme dayanmalı, dosya yolları tıklanabilir `file:///` bağlantısı olarak verilmelidir.
- Mantık tekrarından kaçın (ortak yardımcılar kullan); mevcut testlerin tamamı değişiklik sonrası yeşil kalmalıdır.
