import csv
import io
from datetime import datetime, timezone as datetime_timezone
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import Dispositivo, PerfilConsumo, SesionConsumo


class PersistenciaConsumoTests(TestCase):
    def setUp(self):
        self.usuario = User.objects.create_user(username='consumidor', password='clave-segura')
        PerfilConsumo.objects.create(usuario=self.usuario)
        self.client.force_login(self.usuario)

    def crear_dispositivo_encendido(self, fecha):
        with patch('core.views.timezone.now', return_value=fecha):
            self.client.post(reverse('dashboard'), {
                'nombre': 'Hervidor',
                'watts': '2000',
            })
        return Dispositivo.objects.get(usuario=self.usuario)

    def test_al_apagar_guarda_duracion_consumo_y_costo(self):
        inicio = datetime(2026, 1, 1, tzinfo=datetime_timezone.utc)
        termino = datetime(2026, 1, 1, 1, tzinfo=datetime_timezone.utc)
        dispositivo = self.crear_dispositivo_encendido(inicio)

        with patch('core.views.timezone.now', return_value=termino):
            self.client.post(reverse('toggle_dispositivo', args=[dispositivo.id]))

        sesion = SesionConsumo.objects.get(dispositivo=dispositivo)
        self.assertEqual(sesion.fecha_termino, termino)
        self.assertEqual(sesion.duracion_segundos, 3600)
        self.assertEqual(sesion.consumo_kwh, Decimal('2.000000'))
        self.assertEqual(sesion.costo_clp, Decimal('270.00'))

    def test_sincronizacion_periodica_y_recarga_conservan_historial(self):
        inicio = datetime(2026, 1, 1, tzinfo=datetime_timezone.utc)
        sincronizacion = datetime(2026, 1, 1, 0, 10, tzinfo=datetime_timezone.utc)
        dispositivo = self.crear_dispositivo_encendido(inicio)

        with patch('core.views.timezone.now', return_value=sincronizacion):
            respuesta = self.client.post(reverse('sincronizar_consumo'))

        sesion = SesionConsumo.objects.get(dispositivo=dispositivo)
        self.assertEqual(sesion.duracion_segundos, 600)
        self.assertEqual(sesion.consumo_kwh, Decimal('0.333333'))
        self.assertEqual(sesion.costo_clp, Decimal('45.00'))
        self.assertEqual(respuesta.json()['total_duracion'], 600)

        with patch('core.views.timezone.now', return_value=sincronizacion):
            pagina = self.client.get(reverse('dashboard'))
        self.assertContains(pagina, 'Historial de Consumo Guardado')
        self.assertContains(pagina, 'Hervidor')
        self.assertContains(pagina, '0.333333')

    def test_exportacion_csv_incluye_bom_sesiones_y_total_solo_del_usuario(self):
        inicio = datetime(2026, 1, 1, tzinfo=datetime_timezone.utc)
        dispositivo = Dispositivo.objects.create(
            usuario=self.usuario,
            nombre='Refrigeración ñ',
            watts_promedio=150,
        )
        SesionConsumo.objects.create(
            usuario=self.usuario,
            dispositivo=dispositivo,
            nombre_dispositivo=dispositivo.nombre,
            watts_promedio=150,
            tarifa_kwh_clp=Decimal('135.00'),
            fecha_inicio=inicio,
            fecha_termino=inicio,
            duracion_segundos=3723,
            consumo_kwh=Decimal('1.234567'),
            costo_clp=Decimal('166.67'),
        )

        otro_usuario = User.objects.create_user(username='otro', password='clave-segura')
        otro_dispositivo = Dispositivo.objects.create(
            usuario=otro_usuario,
            nombre='Privado',
            watts_promedio=100,
        )
        SesionConsumo.objects.create(
            usuario=otro_usuario,
            dispositivo=otro_dispositivo,
            nombre_dispositivo=otro_dispositivo.nombre,
            watts_promedio=100,
            tarifa_kwh_clp=Decimal('135.00'),
            fecha_inicio=inicio,
            fecha_termino=inicio,
        )

        respuesta = self.client.get(reverse('exportar_historial_csv'))
        self.assertEqual(respuesta['Content-Type'], 'text/csv; charset=utf-8')
        self.assertIn('attachment; filename="historial_consumo.csv"', respuesta['Content-Disposition'])
        self.assertTrue(respuesta.content.startswith(b'\xef\xbb\xbf'))

        filas = list(csv.reader(io.StringIO(respuesta.content.decode('utf-8-sig'))))
        self.assertEqual(filas[0], ['Fecha', 'Dispositivo', 'Tiempo encendido', 'Consumo kWh', 'Costo CLP'])
        self.assertEqual(filas[1][1:], ['Refrigeración ñ', '01:02:03', '1.234567', '$166.67'])
        self.assertEqual(filas[-1], ['TOTAL ACUMULADO', '', '01:02:03', '1.234567', '$166.67'])
        self.assertNotIn('Privado', respuesta.content.decode('utf-8-sig'))
