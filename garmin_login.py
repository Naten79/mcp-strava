"""
Lance ce script UNE SEULE FOIS en terminal pour authentifier Garmin.
Tes identifiants ne transitent jamais par Claude.

    uv run garmin_login.py
"""
import os
import getpass
from garminconnect import Garmin, GarminConnectAuthenticationError

GARTH_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "garth_tokens")

def main():
    print("=== Authentification Garmin Connect ===")
    print("Tes identifiants restent locaux et ne sont jamais envoyés à Claude.\n")

    email    = input("Email Garmin Connect : ").strip()
    password = getpass.getpass("Mot de passe (masqué) : ")

    print("\nConnexion en cours...")
    try:
        os.makedirs(GARTH_DIR, exist_ok=True)
        client = Garmin(email, password)
        client.login(tokenstore=GARTH_DIR)
        print(f"\n✓ Connecté en tant que : {client.get_full_name()}")
        print(f"✓ Token sauvegardé dans : {GARTH_DIR}")
        print("\nTu peux maintenant utiliser les outils Garmin dans Claude.")
    except GarminConnectAuthenticationError:
        print("\n✗ Email ou mot de passe incorrect.")
    except Exception as e:
        print(f"\n✗ Erreur : {e}")

if __name__ == "__main__":
    main()
