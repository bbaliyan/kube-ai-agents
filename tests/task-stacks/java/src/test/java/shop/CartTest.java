package shop;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class CartTest {
    @Test
    void addsThePrices() {
        assertEquals(3, Cart.total(1, 2));
    }
}
