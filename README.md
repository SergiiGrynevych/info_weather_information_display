# info_weather_information_display
Description: E-paper dashboard for Orange Pi  SV Incepion displays local weather, air raid alerts, power outage  schedules, battery status, and reminders on a Waveshare e-paper display.  Manage reminders, display settings, and data sources through a web  interface on your local network.

## Як виглядає віджет

![Панель 800×480 з погодою, тривогами, графіком світла, батареєю та нагадуваннями](docs/images/dashboard.png)

Панель 800×480 у темній темі. На знімку тестові дані.

## Компоненти

| Компонент | Роль |
| --- | --- |
| Orange Pi Zero 3, 4 ГБ RAM | Запускає сервер і рендерер. Перевірена конфігурація плати використовує Ubuntu 22.04 Jammy ARM64. |
| Монохромний Waveshare 7.5″ e-Paper V2, 800×480 | Підключається через e-Paper Driver HAT та восьмиконтактний кабель. |
| Python, SQLite, HTML/CSS/JavaScript | Сервер віддає вебвіджет і зберігає нагадування, перемикачі та завантажену картинку. |
| Playwright, Chromium, Pillow | Відкривають віджет і перетворюють кадр 800×480 на чорно-біле зображення. |
| `epd7in5_V2.py`, `spidev`, `gpiod` | Передають кадр на Waveshare через SPI і керують лініями GPIO. |
| Bluetooth LE, `aiobmsble` | За потреби зчитують заряд, напругу, струм і потужність з BMS. Для цього режиму потрібен Python 3.12 або новіший. |
| Open-Meteo, Tryvoha.online, YASNO | Джерела прогнозу, статусу повітряної тривоги й графіка відключень. |

## Підключення Waveshare

Підключай кабель при вимкненому живленні плати. У таблиці наведені **фізичні контакти 26-контактної гребінки Orange Pi Zero 3**.

| Провід Waveshare | Контакт Orange Pi | Призначення |
| --- | ---: | --- |
| `VCC` | **1** | 3,3 В |
| `GND` | **6** | Земля |
| `DIN` | **19** | SPI1 MOSI |
| `CLK` | **23** | SPI1 SCLK |
| `CS` | **24** | Апаратний SPI1 CS1 |
| `RST` | **11** | `PC6`, лінія GPIO `70` |
| `DC` | **13** | `PC5`, лінія GPIO `69` |
| `BUSY` | **15** | `PC8`, лінія GPIO `72` |

Якщо на твоїй ревізії Driver HAT є окремий контакт `PWR`, звір його підключення з інструкцією до цієї ревізії. [Розпіновка Orange Pi Zero 3](https://uelectronics.com/wp-content/uploads/2026/01/OrangePi_Zero3_H618_user-manual_v1.3.pdf#page=132) · [Документація Waveshare Driver HAT](https://www.waveshare.com/wiki/E-Paper_Driver_HAT)

У стандартному образі Orange Pi увімкни `spi1-cs1-spidev` через `sudo orangepi-config` і перезавантаж плату. Перевір, що Linux бачить SPI та GPIO. [Налаштування SPI в інструкції Orange Pi](https://uelectronics.com/wp-content/uploads/2026/01/OrangePi_Zero3_H618_user-manual_v1.3.pdf#page=162)

```bash
ls -l /dev/spidev1.1 /dev/gpiochip0
```

## Конфігурація

Сервер і рендерер читають [config.json](config.json) у корені проєкту. У `eink.pins` вказуються **номери ліній усередині `gpiochip`**, тому для фізичних контактів **11, 13 і 15** у поточній схемі в JSON використовуються **70, 69 і 72**.

| Секція | Що можна налаштувати |
| --- | --- |
| `server` | Адреса й порт вебсервера та шлях до SQLite. Типовий порт — `8000`. |
| `weather` | Широта й довгота для Open-Meteo, таймаут і частота оновлення. |
| `alerts` | Код `region` у Tryvoha.online та назва `name` на дисплеї. Типові значення — `kyiv` і `м. Київ`. |
| `yasno` | Ідентифікатори регіону й оператора, таймаут і частота оновлення. Типово запит графіка має таймаут 8 секунд і оновлюється приблизно раз на хвилину. |
| `feeds` | Інтервал повторної спроби й поріг, після якого запит позначається як таймаут. |
| `battery` | Bluetooth-ім’я або адреса BMS, інтервал зчитування та таймаути. Якщо вказано адресу, пошук використовує її. |
| `eink` | Драйвер, `/dev/spidev1.1`, `/dev/gpiochip0`, лінії GPIO, шлях до Chromium, тривалість заставки й режим оновлення. |

У браузері відкрий `http://IP_ORANGE_PI:8000/reminders`. У розділі **«Погода й регіон тривог»** можна зберегти нові координати та регіон у `config.json`. Віджет підхоплює ці зміни без перезапуску. Тут також можна налаштувати вигляд дисплея, вибрати чергу YASNO та завантажити картинку. Після ручного редагування JSON перезапусти сервіси.

![Сторінка нагадувань з відкритими налаштуваннями погоди, тривог і картинки](docs/images/reminders-settings.png)

## Запуск на Ubuntu

Для виводу на фізичний дисплей встанови залежності в підготовлене середовище `.venv312`. [Документація Playwright](https://playwright.dev/python/docs/browsers)

```bash
~/.local/bin/uv pip install --python .venv312/bin/python playwright pillow spidev 'gpiod>=2'
.venv312/bin/python -m playwright install --only-shell chromium
```

Якщо використовуєш Bluetooth-батарею, додай до середовища `aiobmsble`. Якщо браузерний кеш зберігається в іншому місці, зміни `eink.browser_cache`.

Запусти сервер із кореня проєкту. Віджет відкриється на `http://IP_ORANGE_PI:8000/`.

```bash
.venv312/bin/python main.py
```

Для автозапуску сервера й дисплея зупини ручний запуск і виконай:

```bash
.venv312/bin/python install/install_service.py --with-eink
systemctl status weather-display.service weather-eink.service --no-pager
```

Під час запуску рендерер показує заставку, далі перевіряє кадр щосекунди й надсилає його на екран, коли пікселі змінилися.

Дивись [інструкцію з автозапуску, журналів і налаштувань](install/README.md).

## License

© 2026 Sergii Grynevych. All rights reserved. Use, copying, modification and distribution of Sergii Grynevych as author (SV Inception as logo) code is permitted only with the prior written consent of the copyright holder. For commercial license, please contact grinevich.sergey.official@gmail.com
