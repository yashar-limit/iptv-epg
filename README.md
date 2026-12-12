# EPG کانال‌های آمریکا برای IPTV

فایل راهنمای برنامه‌ها (EPG) به فرمت **XMLTV** برای کانال‌های آمریکایی، همراه با **لوگوی کانال‌ها (picon)**، آماده برای استفادهٔ خارجی در پلیرهای IPTV (TiviMate، OTT Navigator، IPTV Smarters و ...).

شناسهٔ هر کانال با استاندارد [iptv-org](https://github.com/iptv-org) یکی است (مثل `CNN.us`، `ESPN.us`، `HBO.us`)، بنابراین با پلی‌لیست‌های رایج آمریکا و سرویس‌های EPG هم‌خوان است. اگر پلی‌لیست شما `tvg-id` نداشته باشد، پلیر از روی نام کانال تطبیق می‌دهد.

## فایل‌ها

```
iptv-us-epg/
├── build_epg.py          # اسکریپت ساخت و به‌روزرسانی EPG
├── channels.json         # لیست کانال‌ها و الگوی تطبیق نام هر کدام
└── output/
    ├── us_epg.xml        # خروجی XMLTV (~۱۰۵ کانال، ~۷ هزار برنامه)
    ├── us_epg.xml.gz     # همان فایل، فشرده (برای هاست کردن، ~۰.۵ مگابایت)
    ├── us_epg_full.xml   # نسخهٔ کامل با تمام کانال‌هایی که تطبیق می‌خورند
    └── mapping_report.txt# گزارش اینکه هر کانال از کدام فید سورس گرفته شد
```

## آدرس آماده (GitHub Pages)

- مخزن: <https://github.com/yashar-limit/iptv-epg>
- EPG کانال‌های منتخب آمریکا (هر ۶ ساعت خودکار به‌روز می‌شود):
  - XML: <https://yashar-limit.github.io/iptv-epg/us_epg.xml>
  - فشرده: <https://yashar-limit.github.io/iptv-epg/us_epg.xml.gz>
- EPG ساخته‌شده از پلی‌لیست شخصی (آمریکا + بریتانیا + کانادا، ۱۱۱۰ کانال — به‌روزرسانی دستی):
  - XML: <https://yashar-limit.github.io/iptv-epg/playlist_epg.xml>
  - فشرده: <https://yashar-limit.github.io/iptv-epg/playlist_epg.xml.gz>

Workflow داخل `.github/workflows/refresh-epg.yml` هر ۶ ساعت EPG کانال‌های منتخب آمریکا را دوباره می‌سازد و کل پوشه `output` را روی GitHub Pages منتشر می‌کند.

## استفاده سریع

```bash
cd iptv-us-epg
python3 build_epg.py            # ساخت EPG (سورس را دانلود و کش می‌کند)
python3 build_epg.py --refresh  # دانلود مجدد سورس
python3 build_epg.py --days 2   # فقط ۲ روز آینده
python3 build_epg.py --all      # همهٔ کانال‌های قابل تطبیق، نه فقط لیست منتخب
```

فقط پایتون ۳ لازم است (بدون کتابخانهٔ اضافی).

## استفاده در پلیر

1. فایل `output/us_epg.xml` (یا `us_epg.xml.gz`) را جایی هاست کنید که پلیر به آن دسترسی داشته باشد، یا از فایل محلی استفاده کنید.
2. در پلیر، آدرس (URL) یا مسیر فایل XMLTV را به‌عنوان EPG اضافه کنید.
3. اگر پلی‌لیست شما `tvg-id` دارد، شناسه‌ها را مطابق `CNN.us` و امثال آن تنظیم کنید؛ در غیر این صورت پلیر از روی `display-name` تطبیق می‌دهد.

### میزبانی

هر جایی که یک فایل استاتیک را سرو می‌کند کافی است:

- **GitHub Pages / GitLab Pages**: فایل `us_epg.xml.gz` را در مخزن بگذارید و لینک raw/pages بگیرید.
- **سرور محلی برای تست**:
  ```bash
  cd output && python3 -m http.server 8000
  # آدرس: http://<IP>:8000/us_epg.xml
  ```
- **Dropbox / Google Drive / هاست شخصی**: لینک مستقیم فایل.
- لینک باید **مستقیم** به فایل XML باشد (نه صفحهٔ دانلود).

## به‌روزرسانی خودکار

سورس رایگان epg.pw حدوداً **۳ روز** برنامه می‌دهد؛ برای اینکه EPG همیشه پر باشد چند بار در روز به‌روزش کنید:

```bash
# هر ۴ ساعت (crontab)
0 */4 * * * cd /home/yashar/iptv-us-epg && python3 build_epg.py && cp output/us_epg.xml.gz /var/www/html/us_epg.xml.gz
```

سورس به مدت ۱۲ ساعت کش می‌شود تا هر اجرا ۲۱۰ مگابایت دوباره دانلود نشود. برای حذف حافظهٔ کش: `rm -rf .cache/`.

## افزودن یا حذف کانال

`channels.json` را ویرایش کنید:

```json
{ "id": "FoxNewsChannel.us", "name": "Fox News Channel", "match": ["fox news channel( hd)?"] }
```

- `id`: شناسهٔ XMLTV (همان `tvg-id`ی که پلیر انتظار دارد).
- `name`: نام نمایشی.
- `match`: الگوهای regex که با **تمام** نام کانال در سورس (حروف کوچک) تطبیق داده می‌شوند (`fullmatch`).

بعد از اجرای اسکریپت، `output/mapping_report.txt` را ببینید: هر کانالی که `MISSING` خورده یعنی در سورس با آن الگو پیدا نشده است. برای دیدن نام‌های موجود در سورس:

```bash
grep -o '<display-name[^>]*>[^<]*' .cache/epg_US.xml | sed 's/.*>//' | sort -u | less
```

## ساخت EPG از پلی‌لیست خودتان

اگر پلی‌لیست M3U دارید (فایل یا URL)، برای همهٔ کانال‌های آن EPG بسازید:

```bash
python3 build_epg.py --playlist /path/to/playlist.m3u
python3 build_epg.py --playlist "https://example.com/playlist.m3u8"

# فقط کانال‌های زندهٔ آمریکا از یک پلی‌لیست بزرگ چندکشوری
python3 build_epg.py --playlist playlist.m3u --group '^US •'

# چند کشور در یک اجرا: آمریکا + بریتانیا + کانادا
python3 build_epg.py --playlist playlist.m3u --group '^(US|UK|CA) •' \
  --source-url https://epg.pw/xmltv/epg_US.xml \
  --source-url https://epg.pw/xmltv/epg_GB.xml \
  --source-url https://epg.pw/xmltv/epg_CA.xml
```

سورس‌های کشوری epg.pw که تست شده‌اند: آمریکا (`epg_US.xml`)، بریتانیا (`epg_GB.xml`) و کانادا (`epg_CA.xml`). برای بقیه کشورها کد کشوری را در آدرس امتحان کنید؛ مثلاً ایران در epg.pw موجود نیست.

- شناسهٔ هر کانال در خروجی دقیقاً برابر `tvg-id` پلی‌لیست شماست (`ABC.us@East`، `CNN.us@HD` و ...) تا پلیر بدون تنظیم اضافه تطبیق دهد.
- لوگو از `tvg-logo` همان پلی‌لیست برداشته می‌شود.
- اگر کانالی `tvg-id` نداشته باشد، شناسه از روی نام ساخته می‌شود و تطبیق با نام انجام می‌گیرد: ابتدا تطبیق دقیق، بعد پیشوند نام (مثل `NBC - EL PASO KTSM` → فید ملی NBC) و در آخر الگوهای `channels.json` (مثل `HGTV` → `Home and Garden Television`).
- `--group REGEX` فقط ورودی‌هایی را نگه می‌دارد که `group-title` آن‌ها با الگو بخواند؛ برای پلی‌لیست‌های بزرگ (VOD + چند کشور) ضروری است.
- خروجی در `output/us_epg_playlist.xml` و گزارش در `output/playlist_report.txt` نوشته می‌شود (کانال‌های بدون داده با `MISSING` مشخص می‌شوند).

## اصلاح piconهای خود پلی‌لیست

بعضی پلیرها لوگو را از `tvg-logo` پلی‌لیست می‌خوانند، نه از EPG. برای اصلاح آن‌ها:

```bash
python3 build_epg.py --playlist playlist.m3u --group '^US •' --fix-playlist
```

یک کپی از پلی‌لیست با `tvg-logo`های سالم (و همان لینک‌های استریم) نوشته می‌شود: `<out>_fixed.m3u`.

⚠️ این فایل شامل لینک‌های اشتراک شماست؛ آن را عمومی نکنید (در `.gitignore` هم هست).

## لوگوی کانال‌ها (picon)

برای هر کانال یک عنصر `<icon src="...">` در خروجی XMLTV اضافه می‌شود. منبع لوگو به این ترتیب انتخاب می‌شود:

1. فیلد `logo` در `channels.json` (آدرس کامل یا فقط نام فایل از مخزن tv-logos، مثل `"logo": "cnn-us.png"`)
2. مخزن [tv-logo/tv-logos](https://github.com/tv-logo/tv-logos) (پوشه‌های آمریکا، بریتانیا و کانادا)
3. لوگوی پلی‌لیست iptv-org
4. لوگوی `logos.json` در iptv-org

در حالت پلی‌لیست، آدرس هر لوگو تست می‌شود و اگر خراب باشد (مثل آدرس‌های پنل خصوصی سرویس‌دهنده) لوگوی جایگزین انتخاب می‌شود. برای غیرفعال کردن لوگوها: `--no-icons`.

## گزینه‌ها

| گزینه | کار |
|---|---|
| `--refresh` | دانلود مجدد سورس |
| `--days N` | فقط N روز آینده |
| `--all` | همهٔ کانال‌های آمریکایی iptv-org که به‌صورت خودکار تطبیق می‌خورند |
| `--playlist FILE_OR_URL` | ساخت EPG برای همهٔ کانال‌های یک پلی‌لیست M3U با شناسه‌های خود پلی‌لیست |
| `--group REGEX` | فقط گروه‌های مشخصی از پلی‌لیست (بر اساس `group-title`) |
| `--source-url URL` | آدرس سورس XMLTV؛ تکرارشدنی برای چند کشور (پیش‌فرض: `epg_US.xml`) |
| `--source-file FILE` | ساخت از یک فایل XMLTV محلی |
| `--out FILE` | مسیر خروجی |
| `--no-gz` | بدون ساخت نسخهٔ فشرده |
| `--no-icons` | بدون لوگوی کانال |
| `--no-icon-check` | بدون بررسی سالم بودن آدرس لوگوها (بررسی در حالت پلی‌لیست پیش‌فرض فعال است) |
| `--time-offset HOURS` | جابه‌جایی زمانی برنامه‌ها (پیش‌فرض `-8`؛ دادهٔ epg.pw ۸ ساعت جلوتر از واقعیت است، برای XMLTV درست `0` بدهید) |
| `--picon-base-url URL` | آدرس عمومی پوشهٔ piconها؛ کانال‌های بدون لوگو یک picon متنی با نام کانال می‌گیرند (مثل `https://user.github.io/repo/picons/`) |
| `--fix-playlist` | ساخت کپی پلی‌لیست با `tvg-logo`های سالم (`<out>_fixed.m3u`) |

## محدودیت‌ها

- دادهٔ EPG از سرویس رایگان [epg.pw](https://epg.pw) می‌آید؛ صحت و تداوم آن تضمینی نیست.
- برخی کانال‌ها ممکن است در سورس نباشند (در گزارش با `MISSING` مشخص می‌شوند)؛ مثلاً در حال حاضر Fox Weather، MeTV، Hallmark Drama و Showtime.
- برخی کانال‌ها چند فید دارند (East/West/Pacific)؛ اسکریپت فید East را ترجیح می‌دهد.
- ساعت برنامه‌ها UTC است (با آفست `+0000`)؛ پلیر آن را به وقت محلی تبدیل می‌کند.
- دادهٔ epg.pw با ۸ ساعت اختلاف زمانی ذخیره شده (بررسی‌شده با برنامه‌های ثابت مثل Kimmel و اخبار شب)؛ اسکریپت به‌صورت پیش‌فرض `-8` ساعت اصلاح می‌کند (`--time-offset 0` برای غیرفعال کردن).
- سورس بریتانیا آفست‌های ناهمگون هم دارد؛ برای آن، آفست هر کانال جداگانه از روی برنامه‌های ثابتش تشخیص و اصلاح می‌شود (برای آمریکا/کانادا انجام نمی‌شود چون ایستگاه‌های محلی واقعاً ساعت محلی متفاوت دارند).
