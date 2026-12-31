import allure
import pytest
from pages.main_page import MainPage
from pages.restaurant_page import RestaurantPage


ADDRESS = "Тихорецкий бульвар, 10"

RESTAURANT = ""  # пусто = взять первый доступный ресторан из выдачи поиска
#RESTAURANT = "Плов центр Бухара"
"""С начала использовал один ресторан, но после нескольких прогонов,
он перестал появляться в списке на странице поиска"""


@allure.feature("Корзина")
@allure.story("Добавление товаров")
@allure.title("Добавление товаров в корзину и проверка счётчика")
@allure.severity(allure.severity_level.CRITICAL)
@allure.tag("smoke", "cart", "delivery")
@pytest.mark.parametrize("products", [3])
def test_add_products_to_cart(driver, products):
    main = MainPage(driver)

    with allure.step("Открыть сайт, установить адрес и открыть ресторан"):
        main.open()
        main.set_address(ADDRESS)
        main.search_restaurant(RESTAURANT)

    rest = RestaurantPage(driver)

    with allure.step("Добавить товары и сверить счётчик корзины"):
        initial = rest.cart_counter() or 0
        added = rest.add_n_products(products)
        assert added == products, f"Добавлено {added} из {products} товаров"

        counter = rest.cart_counter() or 0
        assert counter - initial == products, (
            f"Корзина: было {initial}, стало {counter}, "
            f"ожидалось +{products}")
