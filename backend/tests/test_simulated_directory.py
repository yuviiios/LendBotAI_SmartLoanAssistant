def test_synthetic_records_are_stable_across_lookups():
    from app.services.customer_directory import simulated_profile
    inputs = dict(pan="SYNTH1234X", name="Demo User", phone="0000000012", address="12 Example Rd")
    first = simulated_profile(**inputs)
    assert first == simulated_profile(**inputs)
    assert first.monthly_salary > 0 and first.preapproved_limit >= 100000
