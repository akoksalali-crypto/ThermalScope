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
7. [Pratik Arıza Teşhis İş Akışları](#7-pratik-arıza-teşhis-iş-akışları)
8. [Masaüstü Sistem Tepsisi ve Kiosk Modu](#8-masaüstü-sistem-tepsisi-ve-kiosk-modu)
9. [Tam Klavye Kısayolları ve Fare Hareketleri](#9-tam-klavye-kısayolları-ve-fare-hareketleri)
10. [Klasör Yapısı ve Sorun Giderme](#10-klasör-yapısı-ve-sorun-giderme)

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
  - **Işık Modu Hızlı Önayarları:** **`Parlak Lehim`** (yansımayı azaltır), **`Mat PCB`** (dengeli inceleme), **`BGA Yakın`** (yüksek keskinlik/kontrast).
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

## 7. Pratik Arıza Teşhis İş Akışları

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

---

## 8. Masaüstü Sistem Tepsisi ve Kiosk Modu

### Masaüstü Sistem Tepsisi
- Pencere sağ üst `X` tuşuyla kapatıldığında program tamamen kapanmaz; kameraları serbest bırakıp (sıfır USB/GPU yükü) **sağ alt sistem tepsisine** gizlenir.
- İkinci kez kısayol çalıştırılırsa yeni örnek açılmaz, mevcut pencere öne getirilir.
- **Sağ Tık Menüsü:** Durum bilgisi, **Uygulamayı Aç/Göster**, **Kayıtlar (`captures/`) & Raporlar (`reports/`)**, **Windows Açılışında Başlat**, **Yeniden Başlat** ve **Çıkış**.

### Kiosk Modu (Mini PC)
- Başlatıldığında görev çubuğu gizli tam ekran açılır, Windows ekran/uyku zaman aşımı engellenir.
- Sağ ayar panelini açıp kapatmak için sağ kenardaki dikey **`◀ AYAR`** kulakçığını veya üst bardaki **`Panel`** butonunu kullanabilirsiniz.
- Bakım için masaüstüne dönmek üzere üst bardaki **`Masaüstü`** butonunu veya **`Ctrl + Shift + Alt + X`** kısayolunu kullanın.

---

## 9. Tam Klavye Kısayolları ve Fare Hareketleri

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
| `Space` | Canlı görüntüyü dondur / devam et |
| `C` | Merkez hedefleme artısını aç/kapat |
| `P` | Tepe Tut (Peak Hold) modunu aç/kapat |
| `G` | Canlı Sıcaklık–Zaman grafiğini aç/kapat |
| `M` | Grafiğe olay işareti (`Voltaj`) ekle |
| `S` | Anlık PNG ekran görüntüsü kaydet |
| `R` | Dijital zoom ve pan konumunu sıfırla (`1.0x`) |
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

---

## 10. Klasör Yapısı ve Sorun Giderme

### Dosya ve Klasör Yapısı
- `config.json` — Kamera seçimleri, termal ayarlar, hizalama/cetvel profilleri ve rapor geçmişi
- `captures/` — Anlık `.png` ekran görüntüleri ve `.mp4` video kayıtları
- `reports/` — Tarih ve iş emri numarasına göre klasörlenmiş PDF raporları, Öncesi/Sonrası görselleri ve CSV sıcaklık verileri
- `start_desktop.bat`, `start_kiosk.bat`, `start_kiosk_demo.bat` — Hızlı başlatıcılar
- `install_kiosk.bat`, `uninstall_kiosk.bat`, `install_kiosk.ps1` — Kiosk başlangıç kurulumu/kaldırma

### Sık Karşılaşılan Sorunlar
- **Termal kamera listede görünmüyor:** Aygıt Yöneticisi'nde `libusbK Usb Devices → Infiray Falcon001 5830` görünüyorsa cihaz sürücüsünü kaldırıp Windows standart UVC (`USB Camera`) sürücüsüne geçirin (bkz. [Bölüm 3](#3-donanım-bağlantısı-ve-sürücü-kurulumu-infiray-p2-pro)).
- **Alt çubukta `P2 Pro Y16 (MSMF)` yerine `Standart UVC` görünüyor / sıcaklık `-` çıkıyor:** Kamera başka bir uygulama tarafından kullanılıyor veya USB bant genişliği yetersiz olabilir. Diğer kamera uygulamalarını kapatıp **Kamera → Kameraları Yenile** yapın; kamerayı doğrudan anakart USB 3.0/2.0 portuna takın.
- **`install_kiosk.ps1` çalıştırma izni hatası veriyor:** Doğrudan **`install_kiosk.bat`** dosyasına çift tıklayın; `.bat` dosyası PowerShell ExecutionPolicy kısıtlamasını otomatik aşar.
- **4K mikroskop açılışta görüntü kesiliyor veya siyah ekran oluyor:** `Kamera` sekmesinde **`Açılışta 1080p@60fps + 50Hz`** kutusunu işaretli bırakın ve yalnızca ihtiyaç duyduğunuzda `4K` çözünürlüğe geçin.
- **Termal katman kaymış görünüyor:** `F5 Bindirme` modunda `Alt + Sol Sürükle` ve `Alt + Tekerlek` ile görüntüyü hizaladıktan sonra **`Hizalama → Kalibrasyonu Kaydet`** butonuna basın (sıfırlamak için **Varsayılana Sıfırla**).
