"""
main.py

Punto de entrada del Generador de Audiodescripciones.
Ejecutar con:  python main.py
"""

import wx
import wx.adv  # noqa: F401  (necesario para el cuadro "Acerca de")

from gui import MainFrame


class AudiodescripcionesApp(wx.App):
    def OnInit(self):
        frame = MainFrame()
        frame.Show()
        return True


def main():
    app = AudiodescripcionesApp(False)
    app.MainLoop()


if __name__ == "__main__":
    main()
