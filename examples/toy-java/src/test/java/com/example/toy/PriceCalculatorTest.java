package com.example.toy;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

/**
 * Weak initial test set G0: only three happy-path tests.
 *
 * <p>No boundary cases, no exception cases, no branch coverage of the
 * clamping, express or overweight logic. This is intentional: the toy is
 * used to validate the testgen-agent engineering loop.</p>
 */
class PriceCalculatorTest {

    @Test
    void applyDiscountTenPercent() {
        assertEquals(900, PriceCalculator.applyDiscount(1000, 10));
    }

    @Test
    void shippingFeeSmallParcelStandard() {
        assertEquals(300, PriceCalculator.shippingFee(200, false));
    }

    @Test
    void formatCentsWholeAmount() {
        assertEquals("12.00", PriceCalculator.formatCents(1200));
    }
}
