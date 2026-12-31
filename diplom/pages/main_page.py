import logging
import time

import allure
from selenium.common.exceptions import (
    NoSuchElementException,
    StaleElementReferenceException,
    TimeoutException,
)
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

log = logging.getLogger(__name__)

BASE_URL = "https://market-delivery.yandex.ru"

SEARCH_INPUT = (By.CSS_SELECTOR, "[data-testid='search-input']")

# Поле адреса: маркер активной настройки адреса
ADDRESS_FIELD_CSS = "input[placeholder*='улиц'], input[placeholder*='Улиц']"

# Тексты кнопок подтверждения адреса (реальная кнопка модалки — «Ок»)
CONFIRM_TEXTS = ("Ок", "Да", "Оk", "Сохранить", "Продолжить", "Готово")


class MainPage:
    # Кнопки закрытия баннера согласия с cookies
    COOKIE_BUTTONS = ("Принять", "Принимаю", "Принять все",
                      "Продолжить", "Хорошо", "ОК", "Оk")

    # Локаторы поля адреса. Точное место по дампу — плейсхолдер
    # «Введите улицу и дом»
    ADDRESS_CANDIDATES = [
        (By.CSS_SELECTOR, "input[placeholder*='улиц']"),
        (By.CSS_SELECTOR, "input[placeholder*='Улиц']"),
        (By.CSS_SELECTOR, "[role='dialog'] input"),
        (By.CSS_SELECTOR, "[data-testid*='address']"),
        (By.CSS_SELECTOR, "[data-testid*='Address']"),
    ]

    def __init__(self, driver, timeout: int = 20, short_timeout: int = 5):
        self.driver = driver
        self.wait = WebDriverWait(driver, timeout)
        self.short_wait = WebDriverWait(driver, short_timeout)
        # Список геоподсказок перерисовывается на лету — StaleElementReference
        # игнорируем и продолжаем опрос
        self.suggest_wait = WebDriverWait(
            driver, 10,
            poll_frequency=0.5,
            ignored_exceptions=(StaleElementReferenceException,
                                NoSuchElementException))

    # ---------- Открытие сайта ----------

    @allure.step("Открыть сайт Яндекс Доставки")
    def open(self) -> None:
        self.driver.get(BASE_URL)
        self.wait.until(lambda d: self._ready_state(d))
        self._dismiss_cookie_banner()
        log.info("Сайт открыт")

    def _ready_state(self, d):
        """Страница готова: есть поисковая строка ИЛИ поле адреса."""
        if d.find_elements(By.CSS_SELECTOR, "[data-testid='search-input']"):
            return "search"
        if d.find_elements(By.CSS_SELECTOR, "input"):
            return "address"
        return None

    @allure.step("Закрыть баннер cookies, если он показан")
    def _dismiss_cookie_banner(self):
        """Закрывает баннер согласия с cookies, если он на странице."""
        for text in self.COOKIE_BUTTONS:
            for b in self.driver.find_elements(
                    By.XPATH, f"//button[contains(., '{text}')]"):
                if b.is_displayed():
                    self.driver.execute_script("arguments[0].click();", b)
                    log.info(f"Баннер cookies закрыт кнопкой «{text}»")
                    time.sleep(1)
                    return

    # ---------- Установка адреса ----------

    @allure.step("Установить адрес доставки: {address}")
    def set_address(self, address: str) -> None:
        """Устанавливает адрес доставки: пропускает, если уже выбран,
        подтверждает диалог сайта или вводит адрес вручную."""
        street = address.split(",")[0].strip()
        parts = address.replace(",", " ").split()
        house = parts[-1] if parts and parts[-1].isdigit() else ""

        self._dismiss_cookie_banner()

        def address_state(d):
            dialog = [el for el in d.find_elements(
                          By.XPATH, "//*[text()[normalize-space()='Да']]")
                      if el.is_displayed()]
            if dialog:
                return dialog[0]
            if self._address_input_visible(d):
                return "setup"
            if d.find_elements(By.XPATH, f"//*[contains(., '{street}')]"):
                return "set"
            return None

        try:
            state = self.short_wait.until(address_state)
        except TimeoutException:
            state = None

        if state == "set":
            log.info("Адрес уже установлен — пропускаю установку")
            allure.attach("Адрес уже установлен сайтом — ввод пропущен",
                          name="Состояние адреса",
                          attachment_type=allure.attachment_type.TEXT)
            return

        if state is not None and state != "setup":
            self.driver.execute_script("arguments[0].click();", state)
            log.info("Адрес подтверждён в диалоге «Заказ на этот адрес?»")
        else:
            query = address.replace(",", " ").strip()
            self._enter_address_with_retries(street, house, query)

        log.info(f"Адрес установлен: {address}")

    @allure.step("Ввести адрес вручную (до 3 попыток)")
    def _enter_address_with_retries(self, street: str, house: str,
                                    query: str) -> None:
        """Вводит адрес в поле до 3 попыток. Успех: улица появилась
        на странице и поле адреса закрылось."""
        for attempt in range(1, 4):
            log.warning(f"Попытка ввода адреса #{attempt}")
            if attempt > 1:
                try:
                    self.driver.find_element(By.TAG_NAME, "body") \
                        .send_keys(Keys.ESCAPE)
                    time.sleep(1)
                except Exception:
                    pass

            field = self._find_address_field()
            if field is None:
                self._dump_address_screen()
                raise RuntimeError("Поле ввода адреса не найдено")

            field.clear()
            field.send_keys(query)
            time.sleep(2)   # список геоподсказок подгружается не мгновенно

            chosen = self._click_address_suggest(street, house)
            if chosen:
                time.sleep(2)
                try:
                    val = field.get_attribute("value") or ""
                except StaleElementReferenceException:
                    val = ""
                if val and query not in val:
                    log.warning(f"Поле после клика: {val!r} — "
                                f"подсказка принята сайтом")
                    # Подтверждение выбранного адреса Enter-ом
                    try:
                        field.send_keys(Keys.ENTER)
                        log.warning("Подтверждение выбранного адреса Enter-ом")
                        time.sleep(2)
                    except StaleElementReferenceException:
                        pass
                if self._address_input_visible(self.driver):
                    # Поле ещё открыто — жмём «Ок» модалки
                    self._confirm_address_dialog()

            if not chosen:
                try:
                    field = self._refresh_field()
                    field.send_keys(Keys.ARROW_DOWN)
                    field.send_keys(Keys.ENTER)
                    log.warning("Подсказка выбрана клавиатурой: "
                                "ArrowDown + Enter")
                except Exception as e:
                    log.warning(f"Клавиатурный выбор не удался: {e}")

            if self._wait_address_applied(street, timeout=45):
                log.info(f"Адрес принят сайтом с попытки #{attempt}")
                allure.attach(f"Адрес принят сайтом с попытки #{attempt}",
                              name="Результат установки адреса",
                              attachment_type=allure.attachment_type.TEXT)
                return
            log.warning("Адрес после попытки не подтвердился — "
                        "пробую ещё раз")

        self._dump_address_state()
        raise RuntimeError(
            "Адрес не установился за 3 попытки — см. дамп выше в логе")

    def _refresh_field(self):
        """Переищет поле адреса: после кликов элемент мог устареть."""
        for loc in self.ADDRESS_CANDIDATES:
            fields = [f for f in self.driver.find_elements(*loc)
                      if f.is_displayed()]
            if fields:
                return fields[0]
        raise NoSuchElementException("Поле адреса не найдено")

    @allure.step("Дождаться применения адреса на странице")
    def _wait_address_applied(self, street: str, timeout: int = 45) -> bool:
        """Ждёт применения адреса: улица на странице И поле адреса
        закрылось. По пути подтверждает кнопками «Ок»/«Да»."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if self._confirm_address_dialog():
                    time.sleep(1)
            except StaleElementReferenceException:
                time.sleep(0.5)
            on_page = self.driver.find_elements(
                By.XPATH, f"//*[contains(., '{street}')]")
            if on_page and not self._address_input_visible(self.driver):
                return True
            time.sleep(1)
        return False

    def _address_input_visible(self, d=None) -> bool:
        """Открыто ли поле ввода адреса — маркер незавершённой настройки."""
        d = d if d is not None else self.driver
        try:
            return any(i.is_displayed() for i in d.find_elements(
                By.CSS_SELECTOR, ADDRESS_FIELD_CSS))
        except StaleElementReferenceException:
            return True

    @allure.step("Выбрать подсказку адреса из списка")
    def _click_address_suggest(self, street: str, house: str) -> bool:
        """Кликает по подсказке адреса. Пункт списка — настоящая кнопка
        (button > span), обработчик выбора висит на button. Кликаем
        кнопку по тексту внутри неё, затем — запасная цепочка целей."""
        wanted = f"{street}, {house}" if house else street

        # Кнопка пункта списка: span с адресом внутри button
        btns = [b for b in self.driver.find_elements(
                    By.XPATH,
                    f"//button[.//span[contains(., '{wanted}')]] | "
                    f"//button[normalize-space(.)='{wanted}']")
                if b.is_displayed()]
        if btns:
            btn = btns[0]
            log.warning(f"Кнопка списка найдена: "
                        f"text={btn.text.strip()[:80]!r}")
            try:
                btn.click()
                log.warning("Подсказка выбрана нативным кликом по кнопке списка")
                return True
            except Exception:
                pass
            try:
                ActionChains(self.driver).move_to_element(btn).click() \
                    .perform()
                log.warning("Подсказка выбрана мышевым кликом по кнопке списка")
                return True
            except Exception:
                pass
            try:
                self.driver.execute_script("arguments[0].click();", btn)
                log.warning("Подсказка выбрана JS-кликом по кнопке списка")
                return True
            except Exception as e:
                log.warning(f"Клик по кнопке списка не удался: {e}")

        # Запасной путь: цепочка «текст → строка → контейнер»
        try:
            suggest = self.suggest_wait.until(
                lambda d: self._pick_suggest(d, street, house))
        except TimeoutException:
            log.warning(f"Подсказок с адресом «{wanted}» не появились в списке")
            return False
        if suggest is None:
            return False

        targets = []
        try:
            targets.append(suggest)
            targets.append(suggest.find_element(By.XPATH, ".."))
            targets.append(suggest.find_element(By.XPATH, "../.."))
        except StaleElementReferenceException:
            targets = [suggest]

        for i, el in enumerate(targets):
            desc = f"цель #{i + 1}: tag={el.tag_name} " \
                   f"text={el.text.strip()[:60]!r}"
            try:
                el.click()
                log.warning(f"Подсказка выбрана нативным кликом ({desc})")
                return True
            except Exception:
                pass
            try:
                ActionChains(self.driver).move_to_element(el).click() \
                    .perform()
                log.warning(f"Подсказка выбрана мышевым кликом ({desc})")
                return True
            except Exception:
                pass
            try:
                self.driver.execute_script("arguments[0].click();", el)
                log.warning(f"Подсказка выбрана JS-кликом ({desc})")
                return True
            except Exception as e:
                log.warning(f"Клик {desc} не удался: {e}")
        return False

    @staticmethod
    def _pick_suggest(d, street: str, house: str = ""):
        """Самый маленький видимый элемент с точным адресом «улица, дом».
        Устаревшие элементы пропускаем: список перерисовывается на лету."""
        wanted = f"{street}, {house}" if house else street
        best = None
        for c in d.find_elements(By.XPATH, f"//*[contains(., '{street}')]"):
            try:
                if not c.is_displayed():
                    continue
                t = (c.text or "").strip()
            except StaleElementReferenceException:
                continue
            if wanted not in t or len(t) - len(wanted) > 40:
                continue
            if best is None or len(t) < len(best.text or ""):
                best = c
        return best

    @allure.step("Подтвердить диалог адреса кнопкой «Ок»/«Да»")
    def _confirm_address_dialog(self) -> bool:
        """Подтверждает модалку адреса кнопками «Ок», «Да» и подобными.
        XPath по normalize-space(.) — полному тексту кнопки: у Яндекса
        текст обёрнут во внутренний span (как у пунктов списка),
        и text()[normalize-space()='Ок'] такой кнопки не видит.
        Порядок кликов: нативный → мышиный → JS."""
        for text in CONFIRM_TEXTS:
            btns = [b for b in self.driver.find_elements(
                        By.XPATH,
                        f"//button[normalize-space(.)='{text}']")
                    if b.is_displayed()]
            if btns:
                btn = btns[-1]   # верхняя из наслоившихся модалок
                try:
                    btn.click()
                    log.warning(
                        f"Адрес подтверждён кнопкой «{text}» (нативный клик)")
                    time.sleep(1)
                    return True
                except Exception:
                    pass
                try:
                    ActionChains(self.driver).move_to_element(btn).click() \
                        .perform()
                    log.warning(
                        f"Адрес подтверждён кнопкой «{text}» (мышиный клик)")
                    time.sleep(1)
                    return True
                except Exception:
                    pass
                try:
                    self.driver.execute_script("arguments[0].click();", btn)
                    log.warning(
                        f"Адрес подтверждён кнопкой «{text}» (JS-клик)")
                    time.sleep(1)
                    return True
                except Exception as e:
                    log.warning(f"Клик по кнопке «{text}» не удался: {e}")
        return False

    @allure.step("Найти поле ввода адреса")
    def _find_address_field(self):
        """Ищет поле адреса. Если оно уже на странице — использует его,
        не открывая новое. Иначе кликает кнопку стартового экрана."""
        self._dismiss_cookie_banner()

        for loc in self.ADDRESS_CANDIDATES:
            fields = [f for f in self.driver.find_elements(*loc)
                      if f.is_displayed()]
            if fields:
                log.info(f"Поле адреса найдено на странице: {loc}")
                return fields[0]

        for text in ("Укажите адрес", "Уточните адрес",
                     "Введите адрес доставки", "Введите адрес"):
            leafs = self.driver.find_elements(
                By.XPATH, f"//*[normalize-space(text())='{text}']")
            visible = [l for l in leafs if l.is_displayed()]
            if visible:
                self.driver.execute_script("arguments[0].click();", visible[0])
                log.info(f"Открыта модалка адреса по элементу «{text}»")
                time.sleep(1)
                break

        for loc in self.ADDRESS_CANDIDATES:
            try:
                field = self.short_wait.until(
                    EC.element_to_be_clickable(loc))
                if field.get_attribute("data-testid") == "search-input":
                    log.warning("Найдена поисковая строка вместо поля адреса")
                    continue
                log.info(f"Поле адреса найдено по локатору: {loc}")
                return field
            except TimeoutException:
                continue
        return None

    @allure.step("Диагностика: дамп всех input и кнопок страницы")
    def _dump_address_screen(self):
        """Диагностика: все input на странице и видимые кнопки."""
        report = []
        for el in self.driver.find_elements(By.CSS_SELECTOR, "input"):
            line = (f"  input placeholder={el.get_attribute('placeholder')!r} "
                    f"visible={el.is_displayed()}")
            log.warning(line)
            report.append(line)
        for el in self.driver.find_elements(By.TAG_NAME, "button"):
            if el.is_displayed() and el.text.strip():
                line = f"  button text={el.text.strip()[:50]!r}"
                log.warning(line)
                report.append(line)
        allure.attach("\n".join(report) or "(пусто)",
                      name="Дамп: поля и кнопки страницы",
                      attachment_type=allure.attachment_type.TEXT)

    @allure.step("Диагностика сбоя установки адреса")
    def _dump_address_state(self):
        """Диагностика сбоя адреса: диалоги, шапка страницы."""
        log.warning(f"URL на момент сбоя: {self.driver.current_url}")
        log.warning(f"Поле адреса открыто: "
                    f"{self._address_input_visible(self.driver)}")
        self._dump_address_screen()
        for i, dlg in enumerate(self.driver.find_elements(
                By.CSS_SELECTOR, "[role='dialog']")):
            try:
                log.warning(f"  dialog #{i}: {dlg.text.strip()[:200]!r}")
            except Exception:
                pass
        chips = self.driver.find_elements(
            By.XPATH, "//*[contains(., 'Тихорецкий')]")
        log.warning(f"Элементов с «Тихорецкий»: {len(chips)}")

    # ---------- Поиск ресторана ----------

    @allure.step("Найти и открыть ресторан: {name}")
    def search_restaurant(self, name: str) -> str:
        """Ищет ресторан и открывает его страницу меню.
        Если name пуст — берёт первый доступный ресторан из выдачи.
        Возвращает название открытого ресторана."""
        query = name.strip() or "еда"   # для автоподбора: общий запрос
        box = self.wait.until(EC.element_to_be_clickable(SEARCH_INPUT))
        box.clear()
        box.send_keys(query)

        target = None
        if name.strip():
            try:
                def find_suggest(d):
                    for c in d.find_elements(By.XPATH, f"//*[contains(., '{name}')]"):
                        t = (c.text or "").strip().lower()
                        if (c.is_displayed() and t.startswith(name.lower())
                                and len(t) - len(name) <= 30):
                            return c
                    return None

                target = self.wait.until(find_suggest)
            except TimeoutException:
                matches = [c.text.strip()[:60] for c in
                           self.driver.find_elements(
                               By.XPATH, f"//*[contains(., '{name}')]")]
                log.warning(f"Подсказка не найдена. Элементы с названием: "
                            f"{matches[:10]}")
                allure.attach("\n".join(matches[:10]) or "(пусто)",
                              name="Подсказка не найдена: что было на странице",
                              attachment_type=allure.attachment_type.TEXT)
                box = self.wait.until(EC.element_to_be_clickable(SEARCH_INPUT))
                box.send_keys(Keys.ENTER)
        else:
            self.wait.until(EC.element_to_be_clickable(SEARCH_INPUT)) \
                .send_keys(Keys.ENTER)

        if target:
            try:
                self.driver.execute_script(
                    "arguments[0].scrollIntoView({block:'center'});", target)
                target.click()
            except Exception:
                self.wait.until(EC.element_to_be_clickable(SEARCH_INPUT)) \
                    .send_keys(Keys.ENTER)

        def on_restaurant_page(d):
            return "/r/" in d.current_url or "placeSlug" in d.current_url

        try:
            self.wait.until(on_restaurant_page)
        except TimeoutException:
            log.info(f"После поиска URL: {self.driver.current_url} — "
                     f"открываю страницу ресторана из выдачи")
            self._open_restaurant_from_search(name)
            self.wait.until(on_restaurant_page)

        title = self.driver.find_elements(
            By.CSS_SELECTOR, "[data-testid='place-header-title']")
        if title and name.strip():
            actual = title[0].text.strip().lower()
            if not any(w in actual for w in name.lower().split() if len(w) > 2):
                log.warning(f"Открыт ресторан «{title[0].text}», "
                            f"а искали «{name}» — проверьте выдачу поиска")

        if title:
            actual = title[0].text.strip() or "неизвестно"
        else:
            actual = self.driver.title.split("—")[0].strip() or "неизвестно"
        log.info(f"Ресторан открыт: {actual} ({self.driver.current_url})")
        allure.attach(f"{actual}\n{self.driver.current_url}",
                      name="Открытый ресторан",
                      attachment_type=allure.attachment_type.TEXT)
        return actual

    @allure.step("Перейти на страницу ресторана со страницы выдачи")
    def _open_restaurant_from_search(self, name: str) -> None:
        """Переходит на страницу ресторана со страницы выдачи поиска.
        Дожидается появления ссылок, при их отсутствии доскролливает."""
        words = [w.lower() for w in name.split() if len(w) > 2]

        def matches(text: str) -> bool:
            t = (text or "").lower()
            return all(w in t for w in words)

        def has_links(d):
            return [a for a in d.find_elements(By.CSS_SELECTOR, "a[href*='/r/']")
                    if a.is_displayed()]

        try:
            self.wait.until(lambda d: has_links(d))
        except TimeoutException:
            log.warning("Ссылок на рестораны нет — доскролливаю выдачу")
            for _ in range(5):
                self.driver.execute_script(
                    "window.scrollBy(0, 800);")
                time.sleep(1)
                if has_links(self.driver):
                    break
            else:
                self._dump_search_page(name)
                raise RuntimeError(
                    "На странице выдачи не появилось ни одной ссылки "
                    "на ресторан — см. дамп выше в логе")

        header = next(iter(self.driver.find_elements(
            By.CSS_SELECTOR, "a[data-testid='place-header-root']")), None)
        if header is not None and name.strip() and matches(header.text):
            href = header.get_attribute("href") or ""
            if "/r/" in href:
                log.info(f"Переход по ссылке из шапки выдачи: {href}")
                self.driver.get(href)
                return

        if not name.strip():
            for a in has_links(self.driver):
                href = a.get_attribute("href") or ""
                if "/r/" in href:
                    log.info(f"Автоподбор: переход по ссылке выдачи: {href}")
                    self.driver.get(href)
                    return
            raise RuntimeError(
                "В выдаче нет ни одной ссылки на ресторан — "
                "проверьте адрес доставки и каталог региона")

        good = [a for a in has_links(self.driver) if matches(a.text)]
        if not good:
            found = [(a.text.strip()[:50], a.get_attribute("href"))
                     for a in has_links(self.driver)]
            log.warning(f"В выдаче нет ресторана «{name}». Найдено: {found[:10]}")
            allure.attach("\n".join(f"{t} -> {h}" for t, h in found[:10]),
                          name="Ссылки в выдаче поиска",
                          attachment_type=allure.attachment_type.TEXT)
            raise RuntimeError(
                f"Ресторан «{name}» не найден в выдаче поиска — "
                f"тест не может проверить нужный ресторан")

        href = good[0].get_attribute("href") or ""
        log.info(f"Переход по ссылке выдачи: {href}")
        self.driver.get(href)

    @allure.step("Диагностика: дамп пустой выдачи поиска")
    def _dump_search_page(self, name: str):
        """Диагностика пустой выдачи: что вообще есть на странице."""
        log.warning(f"URL выдачи: {self.driver.current_url}")
        body = self.driver.find_element(By.TAG_NAME, "body")
        log.warning(f"Текст страницы выдачи: {body.text[:500]!r}")
        links = [a.get_attribute("href")
                 for a in self.driver.find_elements(By.TAG_NAME, "a")][:15]
        log.warning(f"Все ссылки на странице: {links}")
        allure.attach(
            f"URL: {self.driver.current_url}\n\n"
            f"Текст страницы:\n{body.text[:500]}\n\n"
            f"Ссылки:\n" + "\n".join(links),
            name="Дамп выдачи поиска",
            attachment_type=allure.attachment_type.TEXT)
