import csv
from collections import defaultdict
from decimal import Decimal

from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import PerfilConsumo, Dispositivo, SesionConsumo


def iniciar_sesion_consumo(dispositivo, perfil, fecha_inicio=None):
    return SesionConsumo.objects.create(
        usuario=dispositivo.usuario,
        dispositivo=dispositivo,
        nombre_dispositivo=dispositivo.nombre,
        watts_promedio=dispositivo.watts_promedio,
        tarifa_kwh_clp=Decimal(str(perfil.tarifa_kwh_clp)),
        fecha_inicio=fecha_inicio or timezone.now(),
    )


def actualizar_sesion_consumo(sesion, fecha, finalizar=False):
    duracion = max(0, int((fecha - sesion.fecha_inicio).total_seconds()))
    consumo = Decimal(str(sesion.watts_promedio)) * duracion / Decimal('3600000')
    sesion.duracion_segundos = duracion
    sesion.consumo_kwh = consumo.quantize(Decimal('0.000001'))
    sesion.costo_clp = (sesion.consumo_kwh * sesion.tarifa_kwh_clp).quantize(Decimal('0.01'))
    if finalizar:
        sesion.fecha_termino = fecha
    sesion.save(update_fields=[
        'duracion_segundos',
        'consumo_kwh',
        'costo_clp',
        *(['fecha_termino'] if finalizar else []),
    ])


def sincronizar_sesiones(usuario, fecha=None):
    fecha = fecha or timezone.now()
    abiertas = list(
        SesionConsumo.objects.filter(usuario=usuario, fecha_termino__isnull=True)
    )
    for sesion in abiertas:
        actualizar_sesion_consumo(sesion, fecha)

    dispositivos_activos = Dispositivo.objects.filter(usuario=usuario, encendido=True)
    ids_con_sesion = {sesion.dispositivo_id for sesion in abiertas}
    perfil, _ = PerfilConsumo.objects.get_or_create(usuario=usuario)
    for dispositivo in dispositivos_activos.exclude(id__in=ids_con_sesion):
        iniciar_sesion_consumo(dispositivo, perfil, fecha)


def resumen_historial(usuario):
    sesiones = list(SesionConsumo.objects.filter(usuario=usuario).order_by('fecha_inicio', 'id'))
    consumo_por_fecha = defaultdict(Decimal)
    consumo_total = Decimal('0')
    duracion_total = 0
    costo_total = Decimal('0')

    for sesion in sesiones:
        fecha_local = timezone.localtime(sesion.fecha_inicio).date()
        consumo_por_fecha[fecha_local] += sesion.consumo_kwh
        consumo_total += sesion.consumo_kwh
        duracion_total += sesion.duracion_segundos
        costo_total += sesion.costo_clp

    etiquetas = []
    acumulados = []
    acumulado = Decimal('0')
    for fecha, consumo in sorted(consumo_por_fecha.items()):
        acumulado += consumo
        etiquetas.append(fecha.strftime('%d/%m/%Y'))
        acumulados.append(float(acumulado))

    return sesiones, {
        'chart_labels': etiquetas,
        'chart_values': acumulados,
        'total_consumo': float(consumo_total),
        'total_duracion': duracion_total,
        'total_costo': float(costo_total),
        'sesiones_activas': sum(sesion.fecha_termino is None for sesion in sesiones),
    }


def datos_sincronizados(usuario):
    sesiones, resumen = resumen_historial(usuario)
    return {
        **resumen,
        'sesiones': [
            {
                'id': sesion.id,
                'duracion_segundos': sesion.duracion_segundos,
                'consumo_kwh': float(sesion.consumo_kwh),
                'costo_clp': float(sesion.costo_clp),
            }
            for sesion in sesiones
            if sesion.fecha_termino is None
        ],
    }


def landing(request):
    return render(request, 'landing.html')


def registro(request):
    if request.user.is_authenticated:
        return redirect('dashboard')

    if request.method == 'POST':
        form = UserCreationForm(request.POST)
        if form.is_valid():
            usuario = form.save()
            PerfilConsumo.objects.create(usuario=usuario)
            login(request, usuario)
            return redirect('dashboard')
    else:
        form = UserCreationForm()
    return render(request, 'registro.html', {'form': form})


@login_required
def dashboard(request):
    perfil, _ = PerfilConsumo.objects.get_or_create(usuario=request.user)

    if request.method == 'POST':
        nombre = request.POST.get('nombre', '').strip()
        watts = request.POST.get('watts', '').strip()
        if nombre and watts:
            dispositivo = Dispositivo.objects.create(
                usuario=request.user,
                nombre=nombre,
                watts_promedio=float(watts),
                encendido=True
            )
            iniciar_sesion_consumo(dispositivo, perfil)
            return redirect('dashboard')

    sincronizar_sesiones(request.user)
    dispositivos = Dispositivo.objects.filter(usuario=request.user).order_by('-creado_en')
    watts_activos = sum(d.watts_promedio for d in dispositivos if d.encendido)
    historial, resumen = resumen_historial(request.user)
    historial.reverse()

    return render(request, 'dashboard.html', {
        'perfil': perfil,
        'dispositivos': dispositivos,
        'watts_activos': watts_activos,
        'historial': historial,
        'resumen': resumen,
    })


@login_required
@require_POST
def toggle_dispositivo(request, dispositivo_id):
    dispositivo = get_object_or_404(Dispositivo, id=dispositivo_id, usuario=request.user)
    perfil, _ = PerfilConsumo.objects.get_or_create(usuario=request.user)
    ahora = timezone.now()

    if dispositivo.encendido:
        sesion = SesionConsumo.objects.filter(
            dispositivo=dispositivo,
            fecha_termino__isnull=True,
        ).first()
        if sesion is None:
            sesion = iniciar_sesion_consumo(dispositivo, perfil, ahora)
        actualizar_sesion_consumo(sesion, ahora, finalizar=True)
        dispositivo.encendido = False
    else:
        sesiones_abiertas = SesionConsumo.objects.filter(
            dispositivo=dispositivo,
            fecha_termino__isnull=True,
        )
        for sesion in sesiones_abiertas:
            actualizar_sesion_consumo(sesion, ahora, finalizar=True)
        dispositivo.encendido = True
        iniciar_sesion_consumo(dispositivo, perfil, ahora)
    dispositivo.save(update_fields=['encendido'])
    return redirect('dashboard')


@login_required
@require_POST
def sincronizar_consumo(request):
    sincronizar_sesiones(request.user)
    return JsonResponse(datos_sincronizados(request.user))


@login_required
def exportar_historial_csv(request):
    sincronizar_sesiones(request.user)
    sesiones = SesionConsumo.objects.filter(usuario=request.user).order_by(
        '-fecha_inicio',
        '-id',
    )
    duracion_total = 0
    consumo_total = Decimal('0')
    costo_total = Decimal('0')

    respuesta = HttpResponse(content_type='text/csv; charset=utf-8')
    respuesta['Content-Disposition'] = 'attachment; filename="historial_consumo.csv"'
    respuesta.write('\ufeff')
    escritor = csv.writer(respuesta)
    escritor.writerow(['Fecha', 'Dispositivo', 'Tiempo encendido', 'Consumo kWh', 'Costo CLP'])

    for sesion in sesiones:
        fecha_local = timezone.localtime(sesion.fecha_inicio)
        horas, resto = divmod(sesion.duracion_segundos, 3600)
        minutos, segundos = divmod(resto, 60)
        escritor.writerow([
            fecha_local.strftime('%d/%m/%Y %H:%M:%S'),
            sesion.nombre_dispositivo,
            f'{horas:02}:{minutos:02}:{segundos:02}',
            f'{sesion.consumo_kwh:.6f}',
            f'${sesion.costo_clp:.2f}',
        ])
        duracion_total += sesion.duracion_segundos
        consumo_total += sesion.consumo_kwh
        costo_total += sesion.costo_clp

    horas, resto = divmod(duracion_total, 3600)
    minutos, segundos = divmod(resto, 60)
    escritor.writerow([
        'TOTAL ACUMULADO',
        '',
        f'{horas:02}:{minutos:02}:{segundos:02}',
        f'{consumo_total:.6f}',
        f'${costo_total:.2f}',
    ])
    return respuesta


@login_required
@require_POST
def eliminar_dispositivo(request, dispositivo_id):
    dispositivo = get_object_or_404(Dispositivo, id=dispositivo_id, usuario=request.user)
    ahora = timezone.now()
    for sesion in SesionConsumo.objects.filter(
        dispositivo=dispositivo,
        fecha_termino__isnull=True,
    ):
        actualizar_sesion_consumo(sesion, ahora, finalizar=True)
    dispositivo.delete()
    return redirect('dashboard')