# ThermalScope — Elektronik Tamir & Termal-Optik Analiz İstasyonu Kullanım Kılavuzu

ThermalScope; 4K/FHD USB mikroskop (ör. Hayear HY-6210S) ile radyometrik **InfiRay P2 Pro** (`256×384` Y16) termal kamerayı tek bir endüstriyel iş istasyonunda birleştiren, elektronik kart arıza tespiti, kısa devre yakalama, milimetrik ölçüm ve kurumsal Türkçe PDF tamir raporu üretimi için geliştirilmiş bir masaüstü/kiosk uygulamasıdır.

---

## İçindekiler
1. [Genel Bakış ve Sistem Gereksinimleri](#1-genel-bakış-ve-sistem-gereksinimleri)
2. [Kurulum, Başlatma ve Kiosk Otomatik Açılış](#2-kurulum-başlatma-ve-kiosk-otomatik-açılış)
3. [Donanım Bağlantısı ve Sürücü Kurulumu (InfiRay P2 Pro)](#3-donanım-bağlantısı-ve-sürücü-kurulumu-infiray-p2-pro)
4. [Ana Arayüz Rehberi](#4-ana-arayüz-rehberi)
5. [Sağ Kontrol Paneli Sekmeleri](#5-sağ-kontrol-paneli-sekmeleri)
6. [Canlı Sıcaklık–Zaman Isınma Grafiği (`G`)](#6-canlı-sıcaklıkzaman-ısınma-grafiği-g)
7. [ComponentLens — SMD Parça Tanıma ve Envanter Köprüsü (`L`)](#7-componentlens--smd-parça-tanıma-ve-envanter-köprüsü-l)
8. [Pratik Arıza Teşhis İş Akışları](#8-pratik-arıza-teşhis-iş-akışları)
9. [Masaüstü Sistem Tepsisi ve Kiosk Modu](#9-masaüstü-sistem-tepsisi-ve-kiosk-modu)
10. [Tam Klavye Kısayolları ve Fare Hareketleri](#10-tam-klavye-kısayolları-ve-fare-hareketleri)
11. [Klasör Yapısı ve Sorun Giderme](#11-klasör-yapısı-ve-sorun-giderme)

---

## 1. Genel Bakış ve Sistem Gereksinimleri

### Desteklenen Donanım ve Ortam
- **İşletim Sistemi:** Windows 10 / Windows 11 (64-bit)
- **Optik Mikroskop:** DirectShow/UVC uyumlu 4K (`3840×2160`) veya FHD (`1920×1080`) USB mikroskop
- **Termal Kamera:** InfiRay P2 Pro (`VID:PID` `0BDA:5830`, `0BDA:5840` veya `3474:*` — `256×384` Y16/YUY2 radyometrik akış)
- **Demo Simülasyonu (`--demo`):** Fiziksel kamera bağlı olmasa bile 4K demo PCB ve gerçek `256×384` Y16 kısa devre simülasyonuyla tüm özellikler test edilebilir.

### Tek Kod Tabanı, İki Çalışma Modu
| Özellik | Masaüstü Modu (`--desktop` / varsayılan) | Kiosk Modu (`--kiosk`) |
|---|---|---|
| Pencere | Normal pencere + tam ekran (`F11`) | Çerçevesiz tam ekran (Mini PC / BY51 için) |
| Sistem Tepsisi | Aktif (`X` basınca kameraları kapatıp tepsiye iner) | Kapalı |
| Sağ Ayar Paneli | Açık başlar, üst bardan gizlenebilir | Gizli başlar, sağ kenardaki `◀ AYAR` kulakçığıyla açılır |
| Güç / Uyku Yönetimi | Tepsiye alınınca güç tasarrufu (uyku modu) | Ekran ve sistem uyku engeli aktif |
| Çıkış / Kapatma | Tepsi menüsünden **Çıkış** | Üst barda onaylı **Y. Başlat**, **Kapat**, **Masaüstü** (`Ctrl+Shift+Alt+X`) |

---

## 2. Kurulum, Başlatma ve Kiosk Otomatik Açılış

### Hızlı Başlatma Betikleri (Kök Klasör)
- **`start_desktop.bat`:** Uygulamayı konsol açmadan Masaüstü modunda başlatır (varsa `.venv`, yoksa derlenmiş `ThermalScope.exe` kullanır).
- **`start_kiosk.bat`:** Uygulamayı çerçevesiz Kiosk modunda başlatır.
- **`start_kiosk_demo.bat`:** Kiosk modunu sanal Demo PCB/P2 Pro simülasyonuyla açar.

### Komut Satırı Parametreleri
| Parametre | Açıklama |
|---|---|
| `--desktop` | `config.json` içindeki `kiosk_mode` değerini yoksayarak Masaüstü modunda açar |
| `--kiosk` | Çerçevesiz tam ekran Kiosk modunda başlatır (sistem tepsisi kapalı) |
| `--demo` | Fiziksel kameralar yerine sanal Demo akışını zorlar |
| `--no-tray` | Masaüstü modunda sistem tepsisini kapatır; pencere kapatılınca tamamen çıkar |
| `--tray-only` | Pencereyi açmadan doğrudan sistem tepsisinde uykuda başlatır |

### Windows Açılışında Otomatik Kiosk Kurulumu
1. Bilgisayar açılışında Kiosk modunun otomatik başlaması için **`install_kiosk.bat`** dosyasına çift tıklayın (veya kaldırmak için **`uninstall_kiosk.bat`** çalıştırın).
2. PowerShell üzerinden çalıştırmak isterseniz ExecutionPolicy engeline takılmadan şu komutları kullanabilirsiniz:
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\install_kiosk.ps1
   powershell -NoProfile -ExecutionPolicy Bypass -File .\install_kiosk.ps1 -Demo
   powershell -NoProfile -ExecutionPolicy Bypass -File .\install_kiosk.ps1 -Uninstall
   ```
   > **Not:** `install_kiosk.ps1` dosyayı aynı klasörde, `dist\ThermalScopeKiosk\ThermalScope.exe` altında veya `Masaüstü\termal\ThermalScope.exe` içinde arar. Özel bir yol için `-ExePath "C:\Yol\ThermalScope.exe"` verebilirsiniz.

### Taşınabilir `.exe` Paketleri Oluşturma
- **Masaüstü Tek Dosya `.exe`:** `.\build_exe.ps1` → `dist\ThermalScope.exe`
- **Kiosk Paketi:** `.\build_exe.ps1 -Kiosk` → `dist\ThermalScopeKiosk\` (`"kiosk_mode": true` ve kurulum `.bat`/`.ps1` betikleriyle birlikte)

---

## 3. Donanım Bağlantısı ve Sürücü Kurulumu (InfiRay P2 Pro)

### 3 Katmanlı Akıllı Eşleştirme ve Otomatik Yeniden Bağlanma
- Kameralar Windows **DirectShow** ve **Media Foundation** üzerinden `device_path → VID:PID → raw_name → indeks` sırasıyla eşleştirilir. USB port sırası değişse bile 4K mikroskop ile P2 Pro birbirine karışmaz.
- Çalışma sırasında USB kablosu çıkarsa **Watchdog** koruması devreye girer; uygulama çökmeden bekleme ekranına geçer ve her **2 saniyede bir** kamerayı otomatik tarayıp yeniden bağlanır.

### Önemli: InfiRay P2 Pro Windows Sürücü Ayarı (`libusbK` Uyarısı)
ThermalScope, P2 Pro'dan gerçek 16-bit sıcaklık matrisini (`256×384` Y16) **Windows standart UVC kamera sürücüsü** (`CAP_MSMF` + `CONVERT_RGB=0`) üzerinden okur.

Kamera PC'ye takıldığı halde listede görünmüyorsa (özellikle daha önce Zadig veya başka yazılımlarla `libusbK`/`WinUSB` kurulduysa):
1. `Win + X` → **Aygıt Yöneticisi**'ni açın.
2. **`libusbK Usb Devices`** (veya `Universal Serial Bus devices`) altında **`Infiray Falcon001 5830`** cihazını bulun.
3. Sağ tıklayıp **Cihazı kaldır** deyin, **"Bu cihazın sürücüsünü kaldırmayı dene"** kutusunu işaretleyip onaylayın; ardından kamerayı çıkarıp yeniden takın *(veya Sürücüyü Güncelleştir → Listeden Seç → **`USB Bileşik Aygıt`** seçin)*.
4. Aygıt Yöneticisi'nde **Kameralar** altında **`USB Camera`** göründüğünde ThermalScope içinde **Kamera → Kameraları Yenile**'ye tıklayın. Alt durum çubuğunda **`P2 Pro Y16 (MSMF)`** yazısını görmelisiniz.

---

## 4. Ana Arayüz Rehberi

### Üst Araç Çubuğu
- **Görüntüleme Modları:**
  - **`F1 4K`:** Yalnızca 4K/FHD mikroskop görüntüsü
  - **`F2 Termal`:** Yalnızca termal kamera görüntüsü
  - **`F3 Yan Yana`:** Sol tarafta mikroskop, sağ tarafta senkron termal görüntü
  - **`F4 PiP`:** Mikroskop üzerinde sürüklenebilir/boyutlandırılabilir termal pencere (sağ alt turuncu tutamaçtan boyutlandırılır)
  - **`F5 Bindirme`:** Termal katmanı mikroskop görüntüsü üzerine şeffaf bindirme (ayarlanabilir opaklık)
  - **`F6 Kıyas`:** Sol tarafta sabit referans kart karesi, sağ tarafta canlı kart (sağlam/arızalı kart karşılaştırması)
  - **`F7 Referans`:** Kıyas modu (`F6`) için anlık karttan referans karesi yakalar ve `F6` moduna geçer
  - **`Komponent (L)`:** Canlı mikroskop görüntüsü üzerinde ROI hedef çerçevesiyle SMD parça tanıma (**ComponentLens**) modunu açar/kapatır
- **Hızlı Kontrol Düğmeleri:**
  - **`Dondur (Space)`:** Görüntüyü ve sıcaklık akışını dondurur / devam ettirir.
  - **`Artı (C)`:** TBK R-2201 tarzı merkez hedefleme artısını ve anlık hedef sıcaklığı rozetini açar/kapatır.
  - **`Grafik (G)`:** Alt kısımdaki Canlı Sıcaklık–Zaman grafiğini açar/gizler.
  - **`Zoom / 1.0x (R)`:** Geçerli dijital zoom oranını gösterir ve tek tıkla `1.0x` konumuna sıfırlar.
  - **`Öncesi` / `Sonrası`:** PDF tamir raporu için onarım öncesi ve sonrası tam çözünürlüklü kareleri hafızaya alır (ekran deklanşör flaşı ile onaylar).
  - **`PDF (F12)`:** Müşteri Tamir Raporu penceresini açar.
  - **`?` (`H`)** ve **`Panel`:** Kısayol kılavuzunu ve sağ ayar panelini kontrol eder.

### Alt Durum Çubuğu
Soldan sağa sırasıyla:
1. **`Lens:`** — Tek tıkla aktif optik lens profilini (`Cetvel`) ve aynı ada sahip `Hizalama` profilini birlikte değiştirir.
2. **Mikroskop & Termal Durumu** — Aktif kamera modu (`P2 Pro Y16 (MSMF)` vb.) ve anlık FPS.
3. **`İmleç:`** — Fare imlecinin tam altındaki pikselin anlık sıcaklığı (`°C` veya `ΔT`).
4. **`Min / Max / Hedef:`** — Karedeki en soğuk, en sıcak ve nişangah hedef noktasındaki sıcaklık değerleri.
5. **Alarm & Kayıt Göstergesi** — Sıcaklık eşiği aşılınca kırmızı alarm rozeti, video kaydında `● REC mm:ss` sayacı.

---

## 5. Sağ Kontrol Paneli Sekmeleri

### 1. `Kamera` Sekmesi
- **Donanım Seçimi:** 4K Mikroskop ve Termal P2 Pro cihaz seçimi, çözünürlük önayarları (`4K 30fps`, `1080p 60fps`, `720p 60fps`), en-boy oranı (`Sığdır`, `Doldur`, `Esnet`), yatay/dikey ayna ve `0°/90°/180°/270°` döndürme.
- **Kameraları Yenile / Açılışta Kiosk Modu:** USB değişimlerini yeniden tarar; Kiosk açılış tercihini kaydeder.
- **Mikroskop Görüntü (UVC):**
  - **Işık Modu Hızlı Önayarları:** **`Parlak Lehim`** (yansımayı azaltır), **`Mat PCB`** (dengeli inceleme), **`BGA Yakın`** (yüksek keskinlik/kontrast), **`SMD OCR`** (lazer kazımalı SMD yazıları için yüksek kontrast ve düşük parlama).
  - **`[-]` `[Slider]` `[+]` Kontrolleri:** Parlaklık, Pozlama (`0=Oto`, `-1..-13=Manuel`), Kontrast, Doygunluk, Keskinlik ve Beyaz Dengesi (`Oto` veya `2800K–6500K`), `50Hz/60Hz` Anti-Flicker ve **Açılışta 1080p@60fps + 50Hz** güvenli başlatma seçeneği.
  - **Sürücü Ayarları / UVC Sıfırla:** Windows DirectShow sürücü penceresini açar veya UVC değerlerini sıfırlar.
- **Sanal Demo Simülasyonu:** Demo modunda `C104` kısa devresini (~84 °C) açıp kapatarak onarım öncesi/sonrası testi yapmanızı sağlar.

### 2. `Termal` Sekmesi
- **Görünüm ve Palet:**
  - **Opaklık (`-` / `+`):** `0%–100%` arası termal bindirme şeffaflığı.
  - **Palet (`F8`):** `Ironbow`, `Rainbow`, `White Hot`, `Black Hot`, `Lava`.
  - **Otomatik Max/Min İşaretçisi (`F9`):** En sıcak ve en soğuk noktayı artı imleçle işaretler.
  - **Merkez Hedef Artısı (`C`) & Örnekleme:** Merkez nişangahı açar/kapatır; `3×3 Ortalama` (düşük gürültü) veya `1×1 Tek Piksel` seçimi sunar; `Merkez` butonu sabitlenen hedefi merkeze alır.
  - **Renk Skalası / Aralık Kilidi (`Span Lock`):** Sıcaklık renk skalasını manuel alt/üst derece aralığına sabitler (sahte sıcak nokta parlamalarını önler).
- **Radyometrik Kalibrasyon & Alarm:**
  - **Emissivity (`0.10–1.00`):** Adımlı kaydırıcı ile yüzey yayım katsayısı (Mat PCB/Lehim Maskesi: `~0.92–0.95`, Mat Siyah IC: `~0.90`, Çıplak Parlak Lehim: `~0.25–0.35`).
  - **Ortam Sıcaklığı / Kalibrasyon Ofseti:** Yansıyan ortam telafisi ve ince °C ofset ayarı.
  - **Sıcaklık Alarmı:** Belirlenen eşik aşılınca kırmızı çerçeve uyarısı, isteğe bağlı **Sesli Uyarı** ve **Oto PNG** otomatik kayıt.
- **Akıllı Teşhis (İzoterm / ΔT / MSX / Tepe Tut):**
  - **İzoterm Eşik:** Yalnızca seçilen °C üzerindeki pikselleri renklendirir.
  - **MSX Kenar:** Mikroskoptan çıkarılan PCB hatlarını ve komponent kenarlarını termal görüntü üzerine kabartır.
  - **Tepe Tut (`P` — Peak Hold):** Anlık kısa devre flaşlarını ve kısa süreli ısı piklerini **`5 sn`**, **`10 sn`** veya **`Sonsuz`** süreyle ekranda iz olarak tutar; **`Sıfırla`** ile izi temizler.
  - **`ΔT Referans Al / Sıfırla`:** Sağlam veya soğuk kartı zemin alarak yalnızca sıcaklık değişimini (`+ΔT °C`) gösterir.
  - **Bölge (`ROI`) Çiz / Sıcaklık Pini:** Ekrana ölçüm kutusu (`Min / Ort / Max`) veya en fazla 8 adet sabit pin (`P1, P2...` ve `dT(P2-P1)`) yerleştirir.

### 3. `Hizalama` Sekmesi
Optik mikroskop ile termal kameranın lens eksen farkını (paralaks) milimetrik olarak hizalar:
- **Profil Yönetimi (`+` / `-`):** Her lens yüksekliği için ayrı hizalama profili kaydedilebilir.
- **5-Parametre Ayarları (`[-]` `[Slider]` `[+]`):** `X Kaydırma (±400 px)`, `Y Kaydırma (±400 px)`, `Ölçek (0.20x–3.00x)`, `Döndürme (±180°)` ve `Yatay / Dikey Ayna`.
- **Doğrudan Görüntü Üzerinden Canlı Hizalama:** Sağ paneli kullanmadan, doğrudan canlı görüntü üzerinde **`Alt + Sol Sürükle`** ile termal katmanı kaydırabilir, **`Alt + Fare Tekerleği`** ile ölçeğini büyütebilirsiniz.
- **4-Nokta Perspektif (`Homografi`):** Mikroskop ve termal kamera farklı açılardan bakıyorsa `4-Nokta Köşeleri Sürükle` ile 4 köşeyi görüntü üzerinde sürükleyerek perspektif yamukluğunu giderebilirsiniz.
- Değişiklikleri kalıcı yapmak için **Kalibrasyonu Kaydet** butonuna basın.

### 4. `Cetvel` Sekmesi
- **Optik Zoom Profili (`+` / `-`):** Her lens büyütmesi için ayrı `px/mm` kalibrasyon profili tutar (durum çubuğundaki `Lens:` menüsüyle ortak çalışır).
- **Kalibrasyon Sihirbazı (`2 Nokta → mm`):** Mikroskop altına gerçek bir referans (cetvel, kumpas ağzı veya 2.54 mm pin aralığı) koyup iki uç arasında çizgi çekin ve gerçek **mm** uzunluğunu girin. Hesaplanan ölçek tüm dijital zoom (`1.0x–8.0x`) ve çözünürlüklerde otomatik korunur ve Merkez Hedef Artısındaki `1 mm` çentiklerini de kalibre eder.
- **Ölçüm Araçları:**
  - `Seçim / PiP`: Normal fare ve PiP taşıma modu
  - `Çizgi (mm/mil)`: İki nokta arası uzunluğu **mm** ve **mil** cinsinden ölçer
  - `Alan (mm²)`: Dikdörtgen alan, en/boy ve `mm²` ölçer
- **Milimetrik Referans Izgara (`F10`):** Görüntü üzerine `0.5 mm` veya `1.0 mm` ölçekli ızgara bindirir.

### 5. `Rapor` Sekmesi
- **Onarım Öncesi / Sonrası Görsel Yakala:** Kıyaslama karelerini yakalar ve `ΔT` farkını özetler.
- **Anlık PNG Kaydet (`S`) & MP4 Video Kaydı:** `captures/` klasörüne yüksek çözünürlüklü PNG veya asenkron MP4 video kaydeder.
- **PDF Müşteri Tamir Raporu (`F12`):**
  - Servis adı, teknisyen, firma logosu, müşteri, iş emri no, **Cihaz Modeli / Arıza Tanımı / Yapılan İşlem** alanlarını içerir.
  - Son girilen **12 cihaz, arıza ve işlem kaydı** otomatik hafızaya alınır ve açılır listeden tek tıkla seçilebilir.
  - **Isınma Grafiğini Rapora Ekle** işaretliyse, `T0`, `Tepe °C` ve `Max Hız (°C/sn)` değerleriyle birlikte grafik tek sayfalık kurumsal Türkçe PDF içine gömülür.
  - Raporlar `reports/<Tarih_İşEmri>/` altına `Rapor_*.pdf`, `before.png`, `after.png`, `thermal_curve.png`, `thermal_curve.csv` ve `report_meta.json` olarak arşivlenir.

---

## 6. Canlı Sıcaklık–Zaman Isınma Grafiği (`G`)

TBK R-2201 analiz mantığıyla kısa devre sırasındaki ani ısı sıçramalarını (`°C/sn`) yakalamak için ana ekranın altında çalışır:
- **Çift + Bölge Eğrisi:**
  - **Turuncu Çizgi (`Hedef`):** Sabit veya `Ctrl+Sol Tık` ile kilitlenen artı noktasının sıcaklığı
  - **Kırmızı Çizgi (`Max`):** Tüm termal karedeki en yüksek sıcaklık
  - **Camgöbeği Kesikli Çizgi (`ROI`):** Aktif bir ROI kutusu çiziliyse bölge maksimumu
- **Canlı Metrikler:** **Başlangıç (`T0`)**, **Anlık Tepe (`Tepe`)** ve son 2.5 sn doğrusal regresyonla hesaplanan **Isınma Hızı (`ΔT/sn`)**.
- **Olay İşaretçisi (`M` veya `Voltaj İşareti`):** DC güç kaynağından karta voltaj verdiğiniz anda grafik üzerine dikey `Voltaj` çizgisi atar.
- **Kontroller:** `60 sn / 120 sn` pencere süresi, **`Oto Tetik`** (+0.5 °C/sn artış algılayınca grafiği sıfırlayıp otomatik başlatır), `Duraklat`, `Sıfırla` ve UTF-8 BOM uyumlu **`CSV Dışa Aktar`**.

---

## 7. ComponentLens — SMD Parça Tanıma ve Envanter Köprüsü (`L`)

**ComponentLens**, 4K/FHD mikroskop görüntüsü üzerinden SMD komponentleri ve direnç/kondansatör değerlerini **yerel öncelikli (offline-first)** olarak okuyup teknik kartını gösteren, mevcut termal kamera verisiyle birleştiren ve harici envanter programlarıyla REST API / JSON üzerinden konuşabilen entegre analiz modülüdür.

### Temel Yetenekler
- **Çoklu Görüntü Ön İşleme & Hafif ONNX OCR:** `Space` ile tetiklendiğinde ardışık **4 kare** yakalayıp Laplacian keskinlik skoru en yüksek kareyi seçer; lazer kazımalı silik yazıları okumak için **Gri Tonlama + CLAHE + Unsharp Mask**, **Morphological Top-Hat** ve ters polarite filtrelerini uygular. `rapidocr-onnxruntime` motoru Intel N100 işlemcide düşük RAM tüketimiyle çalışır ve eşleşme bulunamazsa `0° / 90° / 180° / 270°` otomatik rotasyon dener.
- **Saf Mantık Pasif Çözücüler:**
  - **SMD Direnç:** `0`/`000` (Jumper), R/K/M notasyonu (`4R7` → `4.7 Ω`, `R010` → `10 mΩ`, `4K7` → `4.7 kΩ`), 3/4 haneli kodlar (`103` → `10 kΩ`, `1002` → `10 kΩ %1`) ve tam **1152 kodlu EIA-96** tablosu (`01C` → `10 kΩ ±1%`).
  - **SMD Kapasitör & İndüktör:** 3 haneli pF/nF/µF (`104` → `100 nF`), tantal (`106A` → `10 µF / 10V`), elektrolitik (`100u/16V`) ve indüktör (`4R7` → `4.7 µH`).
  - **Renk Bantlı Direnç Okuyucu (`Renk Bantlı` modu):** CIE-LAB + HSV renk maskelemesiyle 4 ve 5 bantlı eksenel dirençleri otomatik yön tayiniyle çözer.
  - **OCR Karakter Karışıklık Düzeltici:** Silik baskılarda `0↔O`, `1↔I↔L`, `5↔S`, `8↔B`, `2↔Z` varyasyonlarını SQLite veritabanında otomatik tarar.
- **Offline SQLite Veritabanı (`data/components.db`):** Başlangıçta **532+ yaygın SMD/IC kodu** (`Elektro` kataloğu ile birleştirilmiş `J3Y`, `Y1`, `2TY`, `A7`, `S8`, `AMS1117-3.3`, `CH340G` vb.) ve **1152 EIA-96** koduyla otomatik kurulur. `A7` gibi aynı kodun farklı kılıflarda (`SOT-23` BAV99 / `SOD-323` BAV19WS) bulunduğu durumlarda açılır listeden kılıf seçimi sunar.
- **Metrik Kılıf Tahmini & Termal Füzyon:** Aktif cetvel kalibrasyonu (`px/mm`) kullanılarak parçanın yaklaşık milimetrik boyutu (`2.9×1.6 mm → SOT-23`) tahmin edilir; P2 Pro termal haritasından ROI içindeki sıcaklık (95. persentil) çekilerek parçanın `Tj_max` limitine göre **`NORMAL` / `Yüksek Sıcaklık` / `AŞIRI ISINMA`** rozeti gösterilir.
- **Vektörel Pinout Şeması:** `SOT-23`, `SOT-223`, `TO-252`, `SOT-23-5/6`, `SOIC-8` ve 2 bacaklı diyot/pasif kılıflar için Pin-1 işareti ve katot çizgili vektörel pin diyagramı çizer.
- **OpenCode / AI Vision Fallback & Kendi Kendini Büyüten DB:** Yerel okuma yetersiz kalırsa **`AI ile Yorumla (OpenCode)`** butonu görüntüyü seçili AI profiline gönderir. Sağ paneldeki **`AI`** sekmesinde veya ComponentLens altındaki **`AI & API Ayarları`** penceresinde 4 tek-tık hazır profil bulunur: **`OpenCode`**, **`Gemini API`** (tek API anahtarıyla bulut), **`Ollama (Offline)`** (`qwen2.5vl:3b` ile tamamen internetsiz) ve **`LM Studio`**. İster AI sonucunu ister **hiç AI kullanmadan** kendi belirlediğiniz bir çipi **`DB'ye Öğret`** butonuna basarak (canlı pinout şeması önizlemeli form üzerinden) yerel SQLite veritabanına kalıcı olarak kaydedebilirsiniz.

### Tek Elle Kullanım Akışı
1. **`L`** tuşuna (veya üst bardaki **`Komponent (L)`** butonuna) basın → Mikroskop akışı üzerinde sürüklenebilir/boyutlandırılabilir **ROI hedef çerçevesi** ve sağ **ComponentLens Bilgi Kartı** açılır.
2. Parçayı kutunun içine alın (fare tekerleğiyle zoom, sağ tık sürükle ile kaydırma; parlayan lazer yazılar için paneldeki **`OCR Işık`** butonunu açabilirsiniz).
3. **`Space`** → Görüntüyü dondurur ve ham tam çözünürlüklü kareden kırpıp analiz eder *(tekrar `Space` canlı akışa döner)*.
4. **`R`** → Ters duran yazılar için ROI'yi `90°` döndürüp yeniden analiz eder *(zoom sıfırlamak için `Shift + R`)*.
5. Gerekirse kod kutusuna manuel kod yazıp **`Enter`** veya **`Ara`**'ya basın; çıkan teknik kartta **`Rapor Notuna Ekle`** (F12 PDF raporuna aktarır) veya **`S`** (**`Kartı Kaydet`** — PNG + JSON + `scan_history` kaydı) kullanın.
6. **`Esc`** (veya tekrar **`L`**) → Önceki ThermalScope moduna ve Kiosk panel durumuna geri döner.

### Elektro Canlı Stok & Yerel REST API Köprüsü
ThermalScope, aynı bilgisayarda (veya ağda) çalışan **Elektro Envanter** programının Wi-Fi/HTTP sunucusuyla (`http://127.0.0.1:8765`) çift yönlü çalışır *(çakışmayı önlemek için ThermalScope'un kendi yerel API portu varsayılan **`8766`** olarak ayarlıdır)*:

- **Otomatik Canlı Stok & Raf Sorgusu:** `Space` veya `Ara` ile bir parça tanındığında `Elektro` `/api/stock/search` üzerinden hem ana parça hem muadilleri otomatik sorgulanır; sağ panelde **stok adedi ve raf konumu** (`12 ADET | Raf: B-14`) gösterilir *(Elektro kapalıysa hata vermez, offline devam eder)*.
- **Tek Tıkla Stok Güncelleme & Yeni Kayıt:**
  - **`-1 Düş` / `+1 Ekle`:** Tamirde kullanılan parçayı Elektro'nun `/api/stock/adjust` ucu üzerinden stok ve hareket geçmişine atomik olarak işler.
  - **`Elektro'ya Ekle`:** Elektro'da hiç bulunmayan bir parçayı `/api/stock/quick_add` ile yeni stok kartı olarak kaydeder.
- **ThermalScope Yerel API (`http://127.0.0.1:8766`):**

| Uç Nokta | Yöntem | Açıklama |
|---|---|---|
| `/api/v1/health` | `GET` | Servis, OCR durumu ve SQLite istatistikleri |
| `/api/v1/component/lookup?code=A7&package=SOT-23` | `GET` | SQLite eşleşmeleri + pasif çözücü + EIA-96 JSON yanıtı |
| `/api/v1/component/last` | `GET` | En son okunan komponentin tam JSON çıktısı |
| `/api/v1/component/history?limit=20` | `GET` | Kaydedilmiş tarama geçmişi listesi |
| `/api/v1/events` | `GET` | Gerçek zamanlı tarama bildirimleri için SSE (`text/event-stream`) akışı |
| `/api/v1/component/event` | `POST` | Harici envanter programından stok/raf bilgisini sağ panele iletme köprüsü |

> **Ayarlar (Sağ Panel `AI` Sekmesi veya `AI & API Ayarları` Butonu):** Tüm ayarlar arayüzden kaydedilir (`config.json → component_lens` içine otomatik yazılır): `vision_backend` (`"opencode"` / `"openai_compat"`), `vision_base_url`, `vision_provider_id`, `vision_model`, `api_port` (`8766`), `burst_frame_count` ve Elektro sunucu URL'si (`inventory_endpoint_url`: `http://127.0.0.1:8765`). **`Elektro Bağlantı Testi`** butonuyla bağlantıyı anında doğrulayabilirsiniz.

---

## 8. Pratik Arıza Teşhis İş Akışları

### Senaryo A — Kısa Devreli Kondansatör / Entegre Bulma (DC Voltaj Enjeksiyonu)
1. **`F5 Bindirme`** moduna geçin; **`Alt + Sol Sürükle`** / **`Alt + Tekerlek`** ile termal katmanı mikroskop görüntüsüyle hizalayın.
2. **`C`** ile merkez artısını açın; şüpheli hattı artının altına getirin (veya `Ctrl + Sol Tık` ile noktaya kilitleyin).
3. **`G`** ile alt ısınma grafiğini açın; hızlı kısa devre parlamasını kaçırmamak için **`P`** ile **Tepe Tut (Peak Hold)** modunu açın (`5 sn` veya `10 sn`).
4. DC güç kaynağından voltaj verdiğiniz anda klavyeden **`M`** tuşuna basın → Grafikte `T0` ve `+°C/sn` ısınma hızı hemen hesaplanır, `Tepe Tut` ilk ısınan SMD kondansatörü parlak iz olarak sabitler.
5. Arızalı bölgenin onarım öncesi görüntüsünü **`Öncesi`** butonuyla kaydedin.

### Senaryo B — Sağlam Kart ile Arızalı Kart Kıyaslama (`F7` + `F6`)
1. Mikroskop altına sağlam referans kartı koyun ve **`F7 Referans`** tuşuna basın.
2. Altına arızalı kartı koyduğunuzda sol yarıda sağlam kartı, sağ yarıda canlı arızalı kartı birebir aynı büyütmede inceleyebilirsiniz.

### Senaryo C — Kurumsal PDF Tamir Raporu (`F12`)
1. Tamir öncesi **`Öncesi`**, arızalı parça değişip test geçtikten sonra **`Sonrası`** butonuna basın.
2. **`F12`** ile rapor penceresini açın; gerekiyorsa açılır geçmişten cihaz/arıza/işlem seçin, **"Isınma Grafiğini Rapora Ekle"** kutusunu kontrol edin ve **PDF Oluştur ve Kaydet**'e tıklayın.

### Senaryo D — Isınan / Şüpheli SMD Parçayı Tanıma ve PDF Rapora Ekleme (`L` + `Space`)
1. Termal modda aşırı ısındığını gördüğünüz SMD komponenti odaklayın ve **`L`** ile **ComponentLens** moduna geçin.
2. Parçayı ROI kutusuna ortalayın (gerekirse **`OCR Işık`** açın) ve **`Space`** tuşuna basın → Kod çözülür, kılıf/pinout/muadiller ve parçanın `Tj_max` sıcaklık değerlendirmesi sağ kartta görünür.
3. Sonucu **`Rapor Notuna Ekle`** butonuna basarak hafızaya alın ve **`S`** ile tarama kartını arşivleyin; **`Esc`** ile çıkıp **`F12`** açtığınızda parça özeti **Teknisyen Notu** alanına otomatik doldurulur.

---

## 9. Masaüstü Sistem Tepsisi ve Kiosk Modu

### Masaüstü Sistem Tepsisi
- Pencere sağ üst `X` tuşuyla kapatıldığında program tamamen kapanmaz; kameraları serbest bırakıp (sıfır USB/GPU yükü) **sağ alt sistem tepsisine** gizlenir.
- İkinci kez kısayol çalıştırılırsa yeni örnek açılmaz, mevcut pencere öne getirilir.
- **Sağ Tık Menüsü:** Durum bilgisi, **Uygulamayı Aç/Göster**, **Kayıtlar (`captures/`) & Raporlar (`reports/`)**, **Windows Açılışında Başlat**, **Yeniden Başlat** ve **Çıkış**.

### Kiosk Modu (Mini PC)
- Başlatıldığında görev çubuğu gizli tam ekran açılır, Windows ekran/uyku zaman aşımı engellenir.
- Sağ ayar panelini açıp kapatmak için sağ kenardaki dikey **`◀ AYAR`** kulakçığını veya üst bardaki **`Panel`** butonunu kullanabilirsiniz.
- Bakım için masaüstüne dönmek üzere üst bardaki **`Masaüstü`** butonunu veya **`Ctrl + Shift + Alt + X`** kısayolunu kullanın.

---

## 10. Tam Klavye Kısayolları ve Fare Hareketleri

### Klavye Kısayolları
| Tuş | İşlev |
|---|---|
| `F1` | 4K Mikroskop modu |
| `F2` | Termal Kamera modu |
| `F3` | Yan Yana (4K + Termal) modu |
| `F4` | PiP (Resim İçinde Resim) modu |
| `F5` | Termal Bindirme (Overlay) modu |
| `F6` | Referans / Canlı Kıyaslama modu |
| `F7` | Kıyaslama için referans karesi yakala ve `F6` aç |
| `F8` | Termal renk paletini değiştir |
| `F9` | Otomatik Max/Min işaretçisini aç/kapat |
| `F10` | Milimetrik referans ızgarayı (`0.5/1.0 mm`) aç/kapat |
| `F11` | Tam ekran aç/kapat (Masaüstü modunda) |
| `F12` | PDF Müşteri Tamir Raporu penceresini aç |
| `L` | ComponentLens (SMD Parça Tanıma) modunu aç/kapat |
| `Space` | Canlı görüntüyü dondur / devam et *(ComponentLens modunda: ROI tara / devam et)* |
| `C` | Merkez hedefleme artısını aç/kapat |
| `P` | Tepe Tut (Peak Hold) modunu aç/kapat |
| `G` | Canlı Sıcaklık–Zaman grafiğini aç/kapat |
| `M` | Grafiğe olay işareti (`Voltaj`) ekle |
| `S` | Anlık PNG ekran görüntüsü kaydet *(ComponentLens modunda: PNG + JSON parça kartı kaydet)* |
| `R` | Dijital zoom ve pan konumunu sıfırla (`1.0x`) *(ComponentLens modunda: ROI'yi 90° döndür)* |
| `Shift + R` | Tüm modlarda dijital zoom ve pan konumunu sıfırla (`1.0x`) |
| `Esc` | ComponentLens modundan çık ve önceki görünüme dön |
| `-` / `+` (`=`) | Termal bindirme opaklığını `%5` azalt / artır |
| `H` veya `?` | Klavye kısayolları yardımı |
| `Ctrl + Shift + Alt + X` | Kiosk bakım çıkışı (masaüstüne dön) |

### Fare Hareketleri (Canlı Görüntü Alanı)
| Hareket | İşlev |
|---|---|
| `Fare Tekerleği` | İmlecin olduğu noktaya odaklanarak dijital yakınlaştırma (`1.0x–8.0x`) |
| `Sağ` veya `Orta Tuş Sürükle` | Yakınlaştırılmış görüntüyü kaydırma (Pan) |
| `Ctrl + Sol Tık` | Merkez hedef artısını tıklanan bileşene kilitle |
| `Ctrl + Sağ Tık` | Kilitli hedef artısını ekran merkezine sıfırla |
| `Alt + Sol Sürükle` | Termal katmanı mikroskop üzerinde canlı kaydırarak hizala (X/Y) |
| `Alt + Fare Tekerleği` | Termal katman ölçeğini canlı ayarla |
| `PiP İçi Sürükle / Sağ Alt Köşe` | PiP termal penceresini taşı / boyutlandır |
| `ComponentLens ROI İçi / Sağ Alt Köşe` | ComponentLens hedef çerçevesini taşı / boyutlandır |

---

## 11. Klasör Yapısı ve Sorun Giderme

### Dosya ve Klasör Yapısı
- `config.json` — Kamera seçimleri, termal ayarlar, hizalama/cetvel profilleri, ComponentLens ve rapor geçmişi
- `data/components.db` — ComponentLens offline SQLite veritabanı (`smd_markings`, `eia96_codes`, `scan_history`)
- `data/init_components_db.py` — SQLite veritabanını sıfırdan oluşturan / örnek SMD verilerini yükleyen yardımcı betik
- `captures/` — Anlık `.png` ekran görüntüleri ve `.mp4` video kayıtları (`captures/component_scans/` altında parça kartları)
- `reports/` — Tarih ve iş emri numarasına göre klasörlenmiş PDF raporları, Öncesi/Sonrası görselleri ve CSV sıcaklık verileri
- `start_desktop.bat`, `start_kiosk.bat`, `start_kiosk_demo.bat` — Hızlı başlatıcılar
- `install_kiosk.bat`, `uninstall_kiosk.bat`, `install_kiosk.ps1` — Kiosk başlangıç kurulumu/kaldırma

### Sık Karşılaşılan Sorunlar
- **Termal kamera listede görünmüyor:** Aygıt Yöneticisi'nde `libusbK Usb Devices → Infiray Falcon001 5830` görünüyorsa cihaz sürücüsünü kaldırıp Windows standart UVC (`USB Camera`) sürücüsüne geçirin (bkz. [Bölüm 3](#3-donanım-bağlantısı-ve-sürücü-kurulumu-infiray-p2-pro)).
- **Alt çubukta `P2 Pro Y16 (MSMF)` yerine `Standart UVC` görünüyor / sıcaklık `-` çıkıyor:** Kamera başka bir uygulama tarafından kullanılıyor veya USB bant genişliği yetersiz olabilir. Diğer kamera uygulamalarını kapatıp **Kamera → Kameraları Yenile** yapın; kamerayı doğrudan anakart USB 3.0/2.0 portuna takın.
- **`install_kiosk.ps1` çalıştırma izni hatası veriyor:** Doğrudan **`install_kiosk.bat`** dosyasına çift tıklayın; `.bat` dosyası PowerShell ExecutionPolicy kısıtlamasını otomatik aşar.
- **4K mikroskop açılışta görüntü kesiliyor veya siyah ekran oluyor:** `Kamera` sekmesinde **`Açılışta 1080p@60fps + 50Hz`** kutusunu işaretli bırakın ve yalnızca ihtiyaç duyduğunuzda `4K` çözünürlüğe geçin.
- **Termal katman kaymış görünüyor:** `F5 Bindirme` modunda `Alt + Sol Sürükle` ve `Alt + Tekerlek` ile görüntüyü hizaladıktan sonra **`Hizalama → Kalibrasyonu Kaydet`** butonuna basın (sıfırlamak için **Varsayılana Sıfırla**).
- **Lazer kazımalı SMD yazısı okunamıyor:** ComponentLens panelinde **`OCR Işık`** butonunu açarak parlamayı azaltın, **`R`** ile ROI'yi 90° döndürüp tekrar **`Space`** basın veya **`AI ile Yorumla (OpenCode)`** butonunu kullanın (OpenCode sunucusu bağlantısını **`AI` sekmesi** veya **`AI & API Ayarları → Bağlantıyı Test Et`** üzerinden doğrulayabilirsiniz).
