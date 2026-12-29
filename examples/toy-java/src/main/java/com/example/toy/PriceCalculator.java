package com.example.toy;

import java.util.Locale;

/**
 * Small pricing helper used as the target class of the toy-java project.
 *
 * <p>All money amounts are integer cents. Invalid inputs are rejected with
 * {@link IllegalArgumentException}.</p>
 */
public final class PriceCalculator {

    /** Standard shipping fee for parcels up to 500 g. */
    private static final int LIGHT_PARCEL_FEE = 300;
    /** Standard shipping fee for parcels up to 2000 g. */
    private static final int STANDARD_PARCEL_FEE = 500;
    /** Surcharge for every started kilogram above 2000 g. */
    private static final int EXTRA_KG_FEE = 120;
    /** Flat surcharge for express shipping. */
    private static final int EXPRESS_SURCHARGE = 600;

    private PriceCalculator() {
        // Utility class: not meant to be instantiated.
    }

    /**
     * Applies an integer percentage discount to a price given in cents.
     *
     * <p>The discount amount is rounded to the nearest cent (half up).</p>
     *
     * @param priceCents price in cents, must be &gt;= 0
     * @param percent    discount percentage, must be between 0 and 100 inclusive
     * @return the discounted price in cents
     * @throws IllegalArgumentException if the price is negative or the percentage is out of range
     */
    public static int applyDiscount(int priceCents, int percent) {
        if (priceCents < 0) {
            throw new IllegalArgumentException("priceCents must be >= 0, got " + priceCents);
        }
        if (percent < 0 || percent > 100) {
            throw new IllegalArgumentException("percent must be between 0 and 100, got " + percent);
        }
        if (percent == 0) {
            return priceCents;
        }
        if (percent == 100) {
            return 0;
        }
        long discount = Math.round((long) priceCents * percent / 100.0);
        return (int) (priceCents - discount);
    }

    /**
     * Computes the shipping fee for a parcel.
     *
     * <p>A zero-weight shipment costs 0, even when express shipping is
     * requested. Parcels above 2000 g pay a surcharge of 120 cents for every
     * started kilogram above 2000 g. Express shipping adds 600 cents.</p>
     *
     * @param weightGrams parcel weight in grams, must be &gt;= 0
     * @param express     whether express shipping is requested
     * @return the shipping fee in cents
     * @throws IllegalArgumentException if the weight is negative
     */
    public static int shippingFee(int weightGrams, boolean express) {
        if (weightGrams < 0) {
            throw new IllegalArgumentException("weightGrams must be >= 0, got " + weightGrams);
        }
        if (weightGrams == 0) {
            return 0;
        }
        int base;
        if (weightGrams <= 500) {
            base = LIGHT_PARCEL_FEE;
        } else if (weightGrams <= 2000) {
            base = STANDARD_PARCEL_FEE;
        } else {
            int extraGrams = weightGrams - 2000;
            int extraKilograms = (extraGrams + 999) / 1000;
            base = STANDARD_PARCEL_FEE + extraKilograms * EXTRA_KG_FEE;
        }
        if (express) {
            return base + EXPRESS_SURCHARGE;
        }
        return base;
    }

    /**
     * Formats an amount in cents as a decimal string with two fraction digits,
     * for example {@code 1234 -> "12.34"}.
     *
     * @param cents amount in cents, must be &gt;= 0
     * @return the formatted amount, using {@link Locale#ROOT}
     * @throws IllegalArgumentException if the amount is negative
     */
    public static String formatCents(int cents) {
        if (cents < 0) {
            throw new IllegalArgumentException("cents must be >= 0, got " + cents);
        }
        int whole = cents / 100;
        int fraction = cents % 100;
        return String.format(Locale.ROOT, "%d.%02d", whole, fraction);
    }

    /**
     * Clamps a star rating to the inclusive range 0..5.
     *
     * @param rating raw rating
     * @return the rating clamped to 0..5
     */
    public static int clampRating(int rating) {
        if (rating < 0) {
            return 0;
        }
        if (rating > 5) {
            return 5;
        }
        return rating;
    }
}
