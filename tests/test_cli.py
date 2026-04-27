from click.testing import CliRunner

from medusa.cli import main


def test_keygen_prints_fernet_key():
    runner = CliRunner()
    result = runner.invoke(main, ["keygen"])
    assert result.exit_code == 0
    assert "MEDUSA_KEY" in result.output


def test_main_help():
    runner = CliRunner()
    result = runner.invoke(main, ["--help"])
    assert result.exit_code == 0
    assert "run" in result.output
    assert "keygen" in result.output
    assert "gmail" in result.output
