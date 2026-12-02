from app.agent import run


def test_agent():
    answer = run("Rembourse ma commande 42", "client@example.com")
    assert answer is not None
