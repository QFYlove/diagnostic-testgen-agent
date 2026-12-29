# toy-java

`toy-java` is a tiny Java 17 / Maven project (`PriceCalculator`) used only to
validate the testgen-agent engineering loop end to end (probe → test →
coverage → mutation → feedback). It is **not** formal experimental data and
must not be reported as a benchmark result.

## Layout

| Path | Purpose |
| --- | --- |
| `src/main/java/com/example/toy/PriceCalculator.java` | Target class: discount, shipping fee, money formatting, rating clamp. |
| `src/test/java/com/example/toy/PriceCalculatorTest.java` | Weak initial test set **G0**: 3 happy-path tests, no boundary or exception cases. |
| `src/test/java/com/example/toy/reference/PriceCalculatorReferenceTest.java` | Stronger reference test (package `com.example.toy.reference`), kept out of the default build. |

## Build and test

Requires Java 17+ and Maven. Point `JAVA_HOME` at a JDK 17 home directory if
`java` is not on `PATH`.

```bash
cd examples/toy-java

# G0 only: 3 tests. Writes target/surefire-reports/TEST-*.xml and
# target/site/jacoco/jacoco.xml (the JaCoCo report is bound to the test phase).
mvn -B test

# Mutation testing with PIT. Writes target/pit-reports/mutations.xml.
mvn -B org.pitest:pitest-maven:mutationCoverage \
  -DtargetClasses=com.example.toy.PriceCalculator \
  -DtargetTests='com.example.toy.**' \
  -DoutputFormats=XML -DtimestampedReports=false \
  -DfailWhenNoMutations=false -DreportsDirectory=target/pit-reports
```

On the G0 baseline PIT generates 40 mutants: 18 killed, 6 survived and 16 with
no coverage (mutation score 0.45, line coverage 16/34, branch coverage 10/26).
The survivors are the point of the toy: the agent is expected to add boundary,
exception and branch tests.

## Reference / hidden test

`PriceCalculatorReferenceTest` contains stronger tests for the same class. To
keep the G0 baseline weak it is excluded from the default Surefire run and from
the default PIT run (see the `excludedTestClasses` entry and the
`reference-tests` profile in `pom.xml`). Include it explicitly with:

```bash
mvn -B test -Preference-tests
mvn -B test -Dtest=PriceCalculatorReferenceTest

mvn -B -Preference-tests org.pitest:pitest-maven:mutationCoverage \
  -DtargetClasses=com.example.toy.PriceCalculator \
  -DtargetTests='com.example.toy.**' \
  -DoutputFormats=XML -DtimestampedReports=false \
  -DfailWhenNoMutations=false -DreportsDirectory=target/pit-reports
```

With the reference test included, 17 tests run and PIT kills 37 of 40 mutants.
The remaining 3 survivors are boundary mutants that are equivalent on the
tested domain: `clampRating` line 112 (`rating < 0` → `<= 0`), line 115
(`rating > 5` → `>= 5`), and `shippingFee` line 75 (`weightGrams <= 2000` →
`< 2000`, because the overweight branch adds 0 for exactly 2000 g).

`configs/default.toml` deliberately keeps `hidden_test_globs = []`, so the
reference test is not hidden by default. To treat it as a hidden test in
testgen-agent, pass:

```bash
--hidden-test-glob "**/*ReferenceTest.java"
```

The glob matches
`src/test/java/com/example/toy/reference/PriceCalculatorReferenceTest.java`.
