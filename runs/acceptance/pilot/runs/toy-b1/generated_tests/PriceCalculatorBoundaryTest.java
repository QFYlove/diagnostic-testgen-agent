package com.example.toy.generated;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import com.example.toy.PriceCalculator;
import org.junit.jupiter.api.Test;

/**
 * Boundary and exception tests for PriceCalculator, written by the fake LLM script.
 */
class PriceCalculatorBoundaryTest {

    @Test
    void applyDiscountBoundaryPercentages() {
        assertEquals(0, PriceCalculator.applyDiscount(0, 10));
        assertEquals(1000, PriceCalculator.applyDiscount(1000, 0));
        assertEquals(0, PriceCalculator.applyDiscount(1000, 100));
        assertEquals(0, PriceCalculator.applyDiscount(0, 100));
    }

    @Test
    void applyDiscountRejectsNegativePrice() {
        assertThrows(IllegalArgumentException.class, () -> PriceCalculator.applyDiscount(-1, 10));
        assertThrows(IllegalArgumentException.class, () -> PriceCalculator.applyDiscount(-100, 0));
    }

    @Test
    void applyDiscountRejectsPercentOutOfRange() {
        assertThrows(IllegalArgumentException.class, () -> PriceCalculator.applyDiscount(1000, -1));
        assertThrows(IllegalArgumentException.class, () -> PriceCalculator.applyDiscount(1000, 101));
    }

    @Test
    void applyDiscountRoundsHalfUp() {
        assertEquals(900, PriceCalculator.applyDiscount(1000, 10));
        assertEquals(499, PriceCalculator.applyDiscount(999, 50));
        assertEquals(0, PriceCalculator.applyDiscount(1, 50));
        assertEquals(670, PriceCalculator.applyDiscount(1000, 33));
    }

    @Test
    void shippingFeeWeightBoundaries() {
        assertEquals(0, PriceCalculator.shippingFee(0, false));
        assertEquals(0, PriceCalculator.shippingFee(0, true));
        assertEquals(300, PriceCalculator.shippingFee(1, false));
        assertEquals(300, PriceCalculator.shippingFee(500, false));
        assertEquals(500, PriceCalculator.shippingFee(501, false));
        assertEquals(500, PriceCalculator.shippingFee(2000, false));
        assertEquals(620, PriceCalculator.shippingFee(2001, false));
    }

    @Test
    void shippingFeeExpressSurcharge() {
        assertEquals(900, PriceCalculator.shippingFee(500, true));
        assertEquals(1100, PriceCalculator.shippingFee(2000, true));
        assertEquals(1220, PriceCalculator.shippingFee(2001, true));
    }

    @Test
    void shippingFeeExtraKilogramSteps() {
        assertEquals(620, PriceCalculator.shippingFee(3000, false));
        assertEquals(740, PriceCalculator.shippingFee(3001, false));
    }

    @Test
    void shippingFeeRejectsNegativeWeight() {
        assertThrows(IllegalArgumentException.class, () -> PriceCalculator.shippingFee(-1, false));
        assertThrows(IllegalArgumentException.class, () -> PriceCalculator.shippingFee(-1, true));
    }

    @Test
    void formatCentsSmallAndBoundaryValues() {
        assertEquals("0.00", PriceCalculator.formatCents(0));
        assertEquals("0.05", PriceCalculator.formatCents(5));
        assertEquals("0.99", PriceCalculator.formatCents(99));
        assertEquals("1.00", PriceCalculator.formatCents(100));
        assertEquals("12.34", PriceCalculator.formatCents(1234));
    }

    @Test
    void formatCentsRejectsNegativeAmount() {
        assertThrows(IllegalArgumentException.class, () -> PriceCalculator.formatCents(-1));
    }

    @Test
    void clampRatingClampsToRange() {
        assertEquals(0, PriceCalculator.clampRating(-1));
        assertEquals(0, PriceCalculator.clampRating(0));
        assertEquals(3, PriceCalculator.clampRating(3));
        assertEquals(5, PriceCalculator.clampRating(5));
        assertEquals(5, PriceCalculator.clampRating(6));
    }
}
