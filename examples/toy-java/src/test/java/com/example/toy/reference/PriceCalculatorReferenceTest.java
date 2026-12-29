package com.example.toy.reference;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import com.example.toy.PriceCalculator;
import org.junit.jupiter.api.Test;

/**
 * Stronger reference test for {@link PriceCalculator}.
 *
 * <p>It lives in the separate {@code com.example.toy.reference} package and is
 * excluded from the default Maven test and mutation runs (see pom.xml). It
 * exists to demonstrate hidden-test handling in testgen-agent: hide it with
 * {@code --hidden-test-glob "**&#47;*ReferenceTest.java"} and run it explicitly
 * with the {@code reference-tests} Maven profile when needed.</p>
 */
class PriceCalculatorReferenceTest {

    @Test
    void applyDiscountZeroPercentReturnsPrice() {
        assertEquals(1000, PriceCalculator.applyDiscount(1000, 0));
        assertEquals(0, PriceCalculator.applyDiscount(0, 0));
    }

    @Test
    void applyDiscountHundredPercentReturnsZero() {
        assertEquals(0, PriceCalculator.applyDiscount(1000, 100));
        assertEquals(0, PriceCalculator.applyDiscount(0, 100));
    }

    @Test
    void applyDiscountRoundsHalfUp() {
        assertEquals(900, PriceCalculator.applyDiscount(1000, 10));
        assertEquals(899, PriceCalculator.applyDiscount(999, 10));
        assertEquals(0, PriceCalculator.applyDiscount(1, 50));
        assertEquals(2, PriceCalculator.applyDiscount(5, 50));
        assertEquals(0, PriceCalculator.applyDiscount(0, 10));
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
    void shippingFeeZeroWeightIsFree() {
        assertEquals(0, PriceCalculator.shippingFee(0, false));
        assertEquals(0, PriceCalculator.shippingFee(0, true));
    }

    @Test
    void shippingFeeUpTo500Grams() {
        assertEquals(300, PriceCalculator.shippingFee(1, false));
        assertEquals(300, PriceCalculator.shippingFee(200, false));
        assertEquals(300, PriceCalculator.shippingFee(500, false));
    }

    @Test
    void shippingFeeUpTo2000Grams() {
        assertEquals(500, PriceCalculator.shippingFee(501, false));
        assertEquals(500, PriceCalculator.shippingFee(2000, false));
    }

    @Test
    void shippingFeeOverweightAddsPerStartedKilogram() {
        assertEquals(620, PriceCalculator.shippingFee(2001, false));
        assertEquals(620, PriceCalculator.shippingFee(3000, false));
        assertEquals(740, PriceCalculator.shippingFee(3001, false));
        assertEquals(740, PriceCalculator.shippingFee(4000, false));
    }

    @Test
    void shippingFeeExpressAddsSurcharge() {
        assertEquals(900, PriceCalculator.shippingFee(200, true));
        assertEquals(1100, PriceCalculator.shippingFee(2000, true));
        assertEquals(1220, PriceCalculator.shippingFee(2001, true));
        assertEquals(1340, PriceCalculator.shippingFee(3001, true));
    }

    @Test
    void shippingFeeRejectsNegativeWeight() {
        assertThrows(IllegalArgumentException.class, () -> PriceCalculator.shippingFee(-1, false));
        assertThrows(IllegalArgumentException.class, () -> PriceCalculator.shippingFee(-5, true));
    }

    @Test
    void formatCentsTwoFractionDigits() {
        assertEquals("0.00", PriceCalculator.formatCents(0));
        assertEquals("0.05", PriceCalculator.formatCents(5));
        assertEquals("0.99", PriceCalculator.formatCents(99));
        assertEquals("1.00", PriceCalculator.formatCents(100));
        assertEquals("12.00", PriceCalculator.formatCents(1200));
        assertEquals("12.34", PriceCalculator.formatCents(1234));
    }

    @Test
    void formatCentsRejectsNegativeAmount() {
        assertThrows(IllegalArgumentException.class, () -> PriceCalculator.formatCents(-1));
    }

    @Test
    void clampRatingClampsToZeroThroughFive() {
        assertEquals(0, PriceCalculator.clampRating(-1));
        assertEquals(0, PriceCalculator.clampRating(-100));
        assertEquals(0, PriceCalculator.clampRating(0));
        assertEquals(3, PriceCalculator.clampRating(3));
        assertEquals(5, PriceCalculator.clampRating(5));
        assertEquals(5, PriceCalculator.clampRating(6));
        assertEquals(5, PriceCalculator.clampRating(100));
    }
}
