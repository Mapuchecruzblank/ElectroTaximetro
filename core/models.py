from django.db import models
from django.db.models import Q
from django.contrib.auth.models import User


class PerfilConsumo(models.Model):
    usuario = models.OneToOneField(User, on_delete=models.CASCADE, related_name='perfil_consumo')
    tarifa_kwh_clp = models.FloatField(default=135.0, help_text="Costo por kWh en pesos chilenos")
    presupuesto_mensual_clp = models.FloatField(default=35000.0, help_text="Meta de presupuesto mensual en CLP")

    def __str__(self):
        return f"Perfil de {self.usuario.username} (${self.tarifa_kwh_clp}/kWh)"


class Dispositivo(models.Model):
    usuario = models.ForeignKey(User, on_delete=models.CASCADE, related_name='dispositivos')
    nombre = models.CharField(max_length=100)  # Ej: Hervidor, TV Living, Refrigerador
    watts_promedio = models.FloatField()       # Ej: 2000.0, 120.0, 150.0
    encendido = models.BooleanField(default=False)
    creado_en = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        estado = "ON" if self.encendido else "OFF"
        return f"{self.nombre} ({self.watts_promedio}W) - [{estado}]"


class LecturaConsumo(models.Model):
    usuario = models.ForeignKey(User, on_delete=models.CASCADE, related_name='lecturas')
    dispositivo = models.ForeignKey(Dispositivo, on_delete=models.SET_NULL, null=True, blank=True)
    watts_totales = models.FloatField()
    costo_clp = models.FloatField()
    es_simulado = models.BooleanField(default=True)  # True hoy; False cuando venga del ESP32
    fecha_hora = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        origen = "SIM" if self.es_simulado else "ESP32"
        return f"[{origen}] {self.watts_totales}W -> ${self.costo_clp:.2f} CLP ({self.fecha_hora:%H:%M:%S})"


class SesionConsumo(models.Model):
    usuario = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sesiones_consumo')
    dispositivo = models.ForeignKey(
        Dispositivo,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sesiones_consumo',
    )
    nombre_dispositivo = models.CharField(max_length=100)
    watts_promedio = models.FloatField()
    tarifa_kwh_clp = models.DecimalField(max_digits=10, decimal_places=2)
    fecha_inicio = models.DateTimeField()
    fecha_termino = models.DateTimeField(null=True, blank=True)
    duracion_segundos = models.PositiveIntegerField(default=0)
    consumo_kwh = models.DecimalField(max_digits=14, decimal_places=6, default=0)
    costo_clp = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    class Meta:
        ordering = ['-fecha_inicio', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['dispositivo'],
                condition=Q(fecha_termino__isnull=True, dispositivo__isnull=False),
                name='una_sesion_abierta_por_dispositivo',
            ),
        ]

    def __str__(self):
        estado = "en curso" if self.fecha_termino is None else "finalizada"
        return f"{self.nombre_dispositivo} - {self.consumo_kwh} kWh ({estado})"