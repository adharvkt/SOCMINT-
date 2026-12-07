from analysis import claimcheck


def test_overlap_and_figures():
    assert claimcheck._overlap("Bank will freeze withdrawals on Monday", "Bank freezes withdrawals on Monday, officials say") > 0.4
    assert claimcheck._label_value("$1.2 million") == 1.2e6


def test_source_kind():
    assert claimcheck.source_kind("Reuters", "https://www.reuters.com/x") == "reliable news"
    assert claimcheck.source_kind("Snopes", "https://www.snopes.com/fact-check/x") == "fact-check"
