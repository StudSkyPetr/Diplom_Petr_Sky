from pages.main_page import MainPage
from pages.restaurant_page import RestaurantPage

def test_add_three_products_to_cart(driver):
    main = MainPage(driver)
    main.open()
    main.search_restaurant("Плов центр")
    rest = RestaurantPage(driver)
    assert rest.add_n_products(3) == 3
    # проверка: счётчик корзины = 3
    badge = rest.wait.until(lambda d: d.find_element(
        By.CSS_SELECTOR, "[data-testid*='cart'], [class*='cart']"))
    assert "3" in badge.text
