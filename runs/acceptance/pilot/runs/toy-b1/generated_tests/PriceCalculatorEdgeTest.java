package com.example.toy.generated;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import com.example.toy.PriceCalculator;
import org.junit.jupiter.api.Test;

/**
 * Additional edge-case tests for PriceCalculator, written by the fake LLM scripts.
 */
class PriceCalculatorEdgeTest {

    @Test
    void applyDiscountAdditionalRoundingCases() {
        assertEquals(10, PriceCalculator.applyDiscount(1000, 99));
        assertEquals(1, PriceCalculator.applyDiscount(1, 1));
        assertEquals(49, PriceCalculator.applyDiscount(50, 1));
        assertEquals(900000, PriceCalculator.applyDiscount(1000000, 10));
        assertEquals(2, PriceCalculator.applyDiscount(5, 50));
    }

    @Test
    void applyDiscountFullRange() {
        assertEquals(0, PriceCalculator.applyDiscount(1000, 100));
        assertEquals(0, PriceCalculator.applyDiscount(0, 0));
        assertEquals(999, PriceCalculator.applyDiscount(999, 0));
    }

    @Test
    void applyDiscountEdgeInvalidCombinations() {
        assertThrows(IllegalArgumentException.class, () -> PriceCalculator.applyDiscount(-5, 0));
        assertThrows(IllegalArgumentException.class, () -> PriceCalculator.applyDiscount(0, -1));
        assertThrows(IllegalArgumentException.class, () -> PriceCalculator.applyDiscount(0, 101));
    }

    @Test
    void shippingFeeLargeParcels() {
        assertEquals(980, PriceCalculator.shippingFee(5001, false));
        assertEquals(1460, PriceCalculator.shippingFee(10000, false));
        assertEquals(2060, PriceCalculator.shippingFee(10000, true));
    }

    @Test
    void shippingFeeZeroAndNegative() {
        assertEquals(0, PriceCalculator.shippingFee(0, false));
        assertThrows(IllegalArgumentException.class, () -> PriceCalculator.shippingFee(-100, true));
    }

    @Test
    void formatCentsMoreValues() {
        assertEquals("0.01", PriceCalculator.formatCents(1));
        assertEquals("0.10", PriceCalculator.formatCents(10));
        assertEquals("1.01", PriceCalculator.formatCents(101));
        assertEquals("9999.99", PriceCalculator.formatCents(999999));
        assertThrows(IllegalArgumentException.class, () -> PriceCalculator.formatCents(-100));
    }

    @Test
    void clampRatingOutOfRangeExtremes() {
        assertEquals(0, PriceCalculator.clampRating(-100));
        assertEquals(5, PriceCalculator.clampRating(100));
        assertEquals(1, PriceCalculator.clampRating(1));
        assertEquals(4, PriceCalculator.clampRating(4));
    }
}
