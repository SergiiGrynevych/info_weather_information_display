# Автозапуск віджета на Orange Pi

Інсталятор створює `weather-display.service`, вмикає його автозапуск і запускає сервер. Віджет доступний на порту `8000` у локальній мережі. Для Bluetooth задано ім’я батареї `PC-5864`.

## Встановлення

Під час копіювання на Orange Pi перенеси каталоги `weather_display/`, `web/` і `install/` разом із кореневим `main.py`. Якщо сервер уже використовує локальний `reminders.sqlite3`, залиш цей файл на Orange Pi, щоб зберегти нагадування та налаштування.

Якщо сервер запущений вручну, зупини його через `Ctrl+C`. У корені проєкту на Orange Pi виконай:

```bash
cd ~/info_weather_information_display
.venv312/bin/python install/install_service.py
systemctl status weather-display.service --no-pager
```

Використовуй уже створене середовище `.venv312` з установленим `aiobmsble`. Запускай інсталятор від звичайного користувача. Він сам викликає `sudo` для встановлення сервісу.

Якщо сервіс був встановлений із попередньою точкою входу `server.py`, виконай ту саму команду встановлення ще раз. Вона оновить шлях запуску на `main.py` і перезапустить сервіс.

Коли статус буде `active (running)`, відкрий `http://IP_ORANGE_PI:8000`. Щоб дізнатися IP-адресу Orange Pi, виконай `hostname -I`.

## Керування

```bash
sudo systemctl restart weather-display.service
sudo systemctl stop weather-display.service
sudo journalctl -u weather-display.service -n 50 --no-pager
```

Сервіс запускає вебвіджет. Для фізичного Waveshare потрібен окремий процес `eink_display.py`.
