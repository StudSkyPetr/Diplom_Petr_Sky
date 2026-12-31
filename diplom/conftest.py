import logging
import os

import allure
import pytest
from selenium import webdriver

log = logging.getLogger(__name__)

# Фиксированная точка: Тихорецкий бульвар (Чертаново, Москва)
GEO = {"latitude": 55.6478, "longitude": 37.6013, "accuracy": 30}

# Постоянные профили: cookies и адрес переживают перезапуск тестов.
# Первый прогон — медленный путь ввода адреса, следующие — быстрый
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROFILE_DIRS = {
    "chrome": os.path.join(BASE_DIR, ".profile_chrome"),
    "edge": os.path.join(BASE_DIR, ".profile_edge"),
    "firefox": os.path.join(BASE_DIR, ".profile_firefox"),
}


def pytest_addoption(parser):
    parser.addoption("--browser", default=None,
                     choices=["chrome", "edge", "firefox"])


@pytest.fixture(params=["chrome", "edge", "firefox"])
def driver(request):
    """Драйвер с фиксированной геолокацией для кросс-браузерного прогона."""
    browser = request.param
    requested = request.config.getoption("--browser")
    if requested and requested != browser:
        # Прогоняем только запрошенный браузер, остальные — мимо
        pytest.skip(f"Запрошен --browser {requested}")
    options = None

    if browser in ("chrome", "edge"):
        if browser == "chrome":
            options = webdriver.ChromeOptions()
#            options.add_argument("-headless")
        else:
            options = webdriver.EdgeOptions()
#        options.add_argument("--headless=new")
        """Можно запустить в закрытом (headless) режиме, т.е. во 
        время тестирования, можно заниматься своими делами, а тест пройдет самостоятельно"""
        # Постоянный профиль: адрес из cookies не теряется между прогонами
        os.makedirs(PROFILE_DIRS[browser], exist_ok=True)
        options.add_argument(f"--user-data-dir={PROFILE_DIRS[browser]}")
        prefs = {"profile.default_content_setting_values.geolocation": 1}
        options.add_experimental_option("prefs", prefs)

        drv = (webdriver.Chrome(options=options) if browser == "chrome"
               else webdriver.Edge(options=options))
        drv.execute_cdp_cmd("Emulation.setGeolocationOverride", GEO)

    elif browser == "firefox":
        options = webdriver.FirefoxOptions()
#        options.add_argument("-headless")
        """Можно запустить в закрытом (headless) режиме, т.е. во 
        время тестирования, можно заниматься своими делами, а тест пройдет самостоятельно"""
        os.makedirs(PROFILE_DIRS["firefox"], exist_ok=True)
        options.profile = webdriver.FirefoxProfile(PROFILE_DIRS["firefox"])
        options.set_preference("geo.prompt.testing", True)
        options.set_preference("geo.prompt.testing.allow", True)
        options.set_preference(
            "geo.wifi.uri",
            'data:application/json,'
            '{"location":{"lat":55.6478,"lng":37.6013,"accuracy":30}}')
        drv = webdriver.Firefox(options=options)

    else:
        raise ValueError(f"Неизвестный браузер: {browser}")

    allure.dynamic.label("browser", browser)

    drv.maximize_window()
    drv.implicitly_wait(0)
    log.info(f"Драйвер запущен: {browser}")

    yield drv

    drv.quit()


@pytest.fixture
def cart_storage():
    """Хранилище корзины: очищается перед каждым тестом,
    чтобы прогон не зависел от состояния предыдущего."""
    storage = {}
    log.info("Хранилище корзины очищено")
    yield storage
    storage.clear()
