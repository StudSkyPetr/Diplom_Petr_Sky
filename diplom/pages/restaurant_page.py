import logging
import re

import allure

from selenium.common.exceptions import (
    NoSuchElementException,
    StaleElementReferenceException,
    TimeoutException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

log = logging.getLogger(__name__)

# Локаторы из официального дампа data-testid сайта
PRODUCT_CARD = (By.CSS_SELECTOR, "[data-testid='product-card-root']")

# Кандидаты кнопки добавления: степпер, кнопка «Заказать», кнопка по тексту
ADD_CANDIDATES = [
    (By.CSS_SELECTOR, "[data-testid='amount-select-increment']"),
    (By.CSS_SELECTOR, "[data-testid='product-card-button']"),
    (By.XPATH, ".//button[contains(., 'Заказать') or contains(., 'Добавить') "
               "or contains(., 'В корзину')]"),
]


class RestaurantPage:
    def __init__(self, driver, timeout: int = 20, short_timeout: int = 5):
        self.driver = driver
        self.wait = WebDriverWait(driver, timeout)
        self.short_wait = WebDriverWait(driver, short_timeout)

    # ---------- Добавление товаров ----------

    @allure.step("Добавить {count} товаров в корзину")
    def add_n_products(self, count: int = 3) -> int:
        """Добавляет `count` товаров из меню, пропуская карточки,
        которые не добавляются (заголовки разделов, товары с опциями
        без подтверждения в модалке)."""
        # Этап 1: дожидаемся окончания загрузки — скелетоны-заглушки исчезают
        try:
            self.wait.until(lambda d: not d.find_elements(
                By.CSS_SELECTOR,
                "[class*='skeleton'], [class*='Skeleton'], "
                "[class*='shimmer'], [class*='Shimmer']"))
            log.info("Меню загрузилось — скелетоны исчезли")
        except TimeoutException:
            log.warning("Скелетоны загрузки не исчезли за 20 с")

        # Этап 2: дожидаемся первой карточки меню
        try:
            self.wait.until(lambda d: len(d.find_elements(*PRODUCT_CARD)) > 0)
        except TimeoutException:
            self._dump_menu_state()
            raise RuntimeError("Карточки товаров не появились на странице")

        added = 0
        idx = 0
        misses = 0
        while added < count:
            cards = self.driver.find_elements(*PRODUCT_CARD)

            # Карточек меньше, чем просмотрено, — ждём подгрузку (ленивый скролл)
            if idx >= len(cards):
                try:
                    self.wait.until(
                        lambda d: len(d.find_elements(*PRODUCT_CARD)) > idx)
                    continue
                except TimeoutException:
                    log.warning(f"Карточек на странице больше нет: "
                                f"добавлено {added} из {count}")
                    break

            card = cards[idx]
            # Скелетон может совпасть с локатором карточки — пропускаем «пустые»
            if not card.text.strip():
                idx += 1
                continue

            self._click_add(card)

            # Клик мог открыть модалку с опциями — подтверждаем добавление в ней
            self._confirm_in_modal()

            try:
                self.short_wait.until(lambda d: self._qty_at(idx) >= 1)
                added += 1
                misses = 0
                log.info(f"Добавлен товар №{added} (счётчик подтверждён)")
            except TimeoutException:
                misses += 1
                log.warning(f"Карточка №{idx} не добавилась — пропускаю её "
                            f"(неподходящая карточка: заголовок или промо)")
            idx += 1

            if misses >= 10:
                log.warning("Десять карточек подряд не добавились — "
                            "остановка, в меню не набрать нужное количество")
                break
        return added

    @allure.step("Подтвердить добавление в модалке опций")
    def _confirm_in_modal(self):
        """Если после клика открылась модалка выбора опций —
        нажимает в ней кнопку добавления в корзину."""
        buttons = [b for b in self.driver.find_elements(
                       By.XPATH,
                       "//button[contains(., 'Добавить') or contains(., 'В корзину') "
                       "or contains(., 'Заказать')]")
                   if b.is_displayed() and b.is_enabled()]
        # Кнопка модалки лежит вне карточек меню — отфильтровываем кнопки карточек
        outside = [b for b in buttons
                   if not b.find_elements(
                       By.XPATH, f"ancestor::*[@data-testid='product-card-root']")]
        if outside:
            self.driver.execute_script("arguments[0].click();", outside[0])
            log.info("Подтверждено добавление в модалке выбора опций")

    def _click_add(self, card):
        """Кликает кнопку добавления в карточке: степпер или «Заказать»."""
        last_exc = None
        for loc in ADD_CANDIDATES:
            try:
                btn = card.find_element(*loc)
                self.driver.execute_script(
                    "arguments[0].scrollIntoView({block:'center'});", btn)
                self.driver.execute_script("arguments[0].click();", btn)
                return
            except NoSuchElementException:
                last_exc = loc
                continue
        raise NoSuchElementException(
            f"Ни одна из кнопок добавления не найдена в карточке: {last_exc}")

    def _qty_at(self, idx: int) -> int:
        """Читает числовое значение степпера в карточке с номером idx."""
        try:
            cards = self.driver.find_elements(*PRODUCT_CARD)
            card = cards[idx]
            nums = [int(e.text) for e in
                    card.find_elements(By.XPATH, ".//*[normalize-space(text())]")
                    if e.text.strip().isdigit() and len(e.text.strip()) <= 2]
            return max(nums) if nums else 0
        except (StaleElementReferenceException, IndexError):
            return 0

    @staticmethod
    def _card_name(card) -> str:
        """Название позиции: aria-label, иначе первая строка с буквами и без цифр."""
        label = (card.get_attribute("aria-label") or "").strip()
        if label:
            return label.split(",")[0].strip()
        for line in card.text.split("\n"):
            line = line.strip()
            if (re.search(r"[а-яА-Яa-zA-Z]{2,}", line)
                    and not re.search(r"\d", line)):
                return line
        return "??"

    # ---------- Счётчик корзины ----------

    @allure.step("Прочитать счётчик корзины")
    def cart_counter(self) -> int:
        """Возвращает количество позиций в корзине."""
        # Стратегия 1: панель корзины — число рядом со словом «товар/позиция»
        try:
            value = self.wait.until(lambda d: self._read_bar())
            return value
        except TimeoutException:
            log.warning("Панели с количеством позиций не нашлось")

        # Стратегия 2: сумма степперов в карточках, с дедупликацией по названию
        totals = {}
        for card in self.driver.find_elements(*PRODUCT_CARD):
            if not card.is_displayed():
                continue
            # Ключ позиции: имя блюда, а не первая строка (там может быть цена)
            label = self._card_name(card)
            nums = [int(e.text) for e in
                    card.find_elements(By.XPATH, ".//*[normalize-space(text())]")
                    if e.text.strip().isdigit() and len(e.text.strip()) <= 2]
            if nums:
                # Дубли DOM — одна и та же позиция, берём максимум, не сумму
                totals[label] = max(totals.get(label, 0), max(nums))

        total = sum(totals.values())
        if total:
            log.info(f"Степперы по позициям: {totals}")
            log.info(f"Корзина посчитана по карточкам: {total} позиций")
            return total

        self._dump_cart_state()
        return 0

    def _read_bar(self):
        """Панель корзины: только количество позиций, не рубли."""
        no_count = []
        for el in self.driver.find_elements(
                By.XPATH,
                "//*[contains(translate(., 'КОРЗ', 'корз'), 'корз')]"):
            if not el.is_displayed() or not el.text.strip():
                continue
            text = el.text
            m = re.search(r"(\d+)\s*(?:товар|пози|блюд)", text)
            if m:
                return int(m.group(1))
            # Числа с ₽ и без слова «товар» — не количество
            if re.search(r"\d", text):
                no_count.append(text[:80])
        if no_count:
            log.info(f"Панели с цифрами без счётчика: {no_count[:3]}")
        return None

    # ---------- Диагностика ----------

    def _dump_menu_state(self):
        """Диагностика состояния меню при сбое загрузки."""
        log.warning(f"URL страницы: {self.driver.current_url}")
        skels = [s.get_attribute("class") for s in self.driver.find_elements(
            By.CSS_SELECTOR,
            "[class*='keleton'], [class*='himmer']")][:5]
        log.warning(f"Скелетонов в DOM: {len(skels)}, классы: {skels}")
        cards = self.driver.find_elements(*PRODUCT_CARD)
        log.warning(f"Элементов PRODUCT_CARD: {len(cards)}")
        for c in cards[:5]:
            log.warning(f"  text={c.text[:60]!r}, class={c.get_attribute('class')!r}")

    def _dump_cart_state(self):
        """Диагностика: всё, что содержит слово «корзина»."""
        for el in self.driver.find_elements(
                By.XPATH,
                "//*[contains(translate(., 'КОРЗ', 'корз'), 'корз')]"):
            if el.is_displayed():
                log.warning(f"  <{el.tag_name}> class={el.get_attribute('class')!r} "
                            f"text={el.text[:80]!r}")
