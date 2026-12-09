# Автозапуск віджета на Orange Pi

Інсталятор створює `weather-display.service`, вмикає його автозапуск і запускає сервер. Сервер і дисплей читають спільний `config.json` з кореня проєкту. Типові налаштування відкривають віджет на порту `8000` у локальній мережі та задають ім’я батареї `PC-5864`.

## Встановлення

Під час копіювання на Orange Pi перенеси каталоги `weather_display/`, `web/` і `install/` разом із `main.py` та `config.json`. Якщо сервер уже використовує локальний `reminders.sqlite3`, залиш цей файл на Orange Pi, щоб зберегти нагадування й налаштування дисплея.

Якщо сервер запущений вручну, зупини його через `Ctrl+C`. У корені проєкту на Orange Pi виконай:

```bash
cd ~/info_weather_information_display
.venv312/bin/python install/install_service.py
systemctl status weather-display.service --no-pager
```

Використовуй уже створене середовище `.venv312` з установленим `aiobmsble`. Запускай інсталятор від звичайного користувача. Він сам викликає `sudo` для встановлення сервісу.

Щоб перейти зі старих сервісів зі змінними середовища, повтори встановлення один раз. Якщо користуєшся фізичним дисплеєм, встановлюй з `--with-eink`, щоб оновити обидва сервіси.

Коли статус буде `active (running)`, відкрий `http://IP_ORANGE_PI:8000`. Щоб дізнатися IP-адресу Orange Pi, виконай `hostname -I`.

## Налаштування `config.json`

- `server` задає адресу, порт і файл SQLite.
- `weather`, `alerts` і `yasno` задають регіон або координати, таймаут і частоту оновлення. `client_poll_seconds` керує тим, як часто браузер перевіряє кеш сервера. За замовчуванням таймаут YASNO становить 8 секунд для зовнішнього HTTP-запиту, а графік перевіряється приблизно раз на хвилину, коли віджет його запитує.
- `feeds` задає інтервал повторної спроби та поріг, після якого довгий запит позначається як таймаут. Віджет показує останній отриманий графік YASNO під час збою.
- `battery` задає ім’я або адресу BMS і часові параметри Bluetooth. Якщо вказано адресу, пошук виконується за нею.
- `eink` задає шлях до драйвера, Chromium і кешу Playwright, SPI/GPIO та режим оновлення. Якщо `url` дорівнює `null`, дисплей використовує адресу і порт із `server`.

У `/reminders` розділ «Погода й регіон тривог» зберігає координати Open-Meteo та код і назву регіону Tryvoha.online в поточний JSON. Віджет підхоплює ці зміни без перезапуску. Для збереження через вебформу користувач сервісу має мати право запису в папку конфігурації.

`eink.full_refresh_every` задає кількість часткових оновлень між повними. Типове значення — `30`. Перший кадр оновлюється повністю, а однакові кадри пропускаються. Повний цикл може дати спалах і прибирає сліди попереднього зображення. Якщо сліди накопичуються, зменш це значення.

Відносні шляхи в JSON рахуються від папки цього файлу. Можна передати інший файл через `--config /шлях/до/config.json` інсталятору, серверу або скрипту дисплея. Після редагування файлу, який уже використовують сервіси, достатньо їх перезапустити.

```bash
sudo systemctl restart weather-display.service weather-eink.service
```

## Керування

```bash
sudo systemctl restart weather-display.service
sudo systemctl stop weather-display.service
sudo journalctl -u weather-display.service -n 50 --no-pager
```

## Автозапуск дисплея Waveshare

Скопіюй у корінь проєкту на Orange Pi `eink_display.py` і `eink_waveshare.py` та залиш там драйвер `epd7in5_V2.py`. Типовий `eink.browser_cache` вказує на `/home/orangepi/.cache/ms-playwright`. Якщо Chromium встановлено в іншій папці, зміни цей шлях у JSON.

Зупини запущений вручну `eink_display.py` через `Ctrl+C`, щоб дисплеєм керував один процес. Якщо вебсервер теж запущений вручну, зупини його перед встановленням.

```bash
cd ~/info_weather_information_display
.venv312/bin/python install/install_service.py --with-eink
systemctl status weather-display.service weather-eink.service --no-pager
```

`weather-eink.service` стартує після вебсервера і перевіряє зображення щосекунди. Для доступу до SPI та GPIO процес дисплея працює від `root` із налаштуваннями `/dev/spidev1.1`, `/dev/gpiochip0` і лініями `70 69 72`.

Якщо Chromium або сторінка не запускається, дисплей показує повідомлення про збій, а сервіс повторює спробу. Помилки джерел даних видно у відповідних блоках віджета. Журнал обох сервісів допоможе перевірити помилки SPI, GPIO, Bluetooth і зовнішніх API.

```bash
sudo journalctl -u weather-display.service -u weather-eink.service -f
sudo systemctl restart weather-eink.service
sudo systemctl disable --now weather-eink.service
```
