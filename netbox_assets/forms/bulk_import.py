from django import forms
from django.core.exceptions import ObjectDoesNotExist
from django.utils.text import slugify

from dcim.models import (
    Device,
    DeviceType,
    Location,
    Manufacturer,
    Module,
    ModuleBay,
    ModuleType,
    RackType,
    Site,
)
from netbox.context import current_request
from netbox.forms import (
    NestedGroupModelImportForm,
    NetBoxModelImportForm,
    PrimaryModelImportForm,
)
from tenancy.models import Contact, Tenant
from utilities.exceptions import PermissionsViolation
from utilities.forms.fields import CSVChoiceField, CSVModelChoiceField
from utilities.permissions import get_permission_for_model

from ..choices import AssetStatusChoices, HardwareKindChoices
from ..models import *
from ..utils import get_plugin_setting

__all__ = (
    'AssetImportForm',
    'AssetModuleEndImportForm',
    'AssetRoleImportForm',
)


class ImportUserMixin:
    """
    Objects that an import form looks up or creates itself, not through one of
    its fields, with the permissions of the importing user, as NetBox does for
    its fields:

    - the bulk import view of NetBox restricts the querysets of the fields to
      the objects that the user may view, and NetBox 4.7.7 resolves the
      columns that reference a related object by an attribute (`site.slug`)
      only among them (get_related_filter());
    - NetBox 4.7.7 requires the permission to add the related objects that an
      import creates.

    The user is the `user` passed to the form (by the bulk import view of
    NetBox 4.7.7 and later), else the user of the current request. Outside a
    request and without a user, nothing is restricted, like the querysets of
    the fields.
    """

    def __init__(self, data=None, *args, user=None, **kwargs):
        if user is not None:
            kwargs['user'] = user
        super().__init__(data, *args, **kwargs)
        self.import_user = user

    def get_import_user(self):
        if self.import_user is not None:
            return self.import_user
        request = current_request.get()
        return request.user if request is not None else None

    def restrict(self, queryset, action='view'):
        """The objects of the queryset that the importing user may `action`."""
        user = self.get_import_user()
        return queryset if user is None else queryset.restrict(user, action)

    def related_filter(self, path, field_name, value):
        """
        Filter for objects related through `path` to the object that `value`
        identifies in the field `field_name`, to limit the queryset of one
        field by the value of another.
        """
        if hasattr(self, 'get_related_filter'):
            # NetBox 4.7.7 and later: considers only objects the user may view
            return self.get_related_filter(path, field_name, value)
        return {f'{path}__{self.fields[field_name].to_field_name}': value}


#
# Asset roles
#


class AssetRoleImportForm(NestedGroupModelImportForm):
    parent = CSVModelChoiceField(
        queryset=AssetRole.objects.all(),
        required=False,
        to_field_name='name',
        help_text='Name of parent role',
        error_messages={
            'invalid_choice': 'Asset role not found.',
        },
    )

    class Meta:
        model = AssetRole
        fields = (
            'name',
            'slug',
            'parent',
            'color',
            'description',
            'owner',
            'comments',
            'tags',
        )


#
# Assets
#


class AssetImportForm(ImportUserMixin, PrimaryModelImportForm):
    hardware_kind = CSVChoiceField(
        choices=HardwareKindChoices,
        required=True,
        help_text='What kind of hardware is this.',
    )
    manufacturer = CSVModelChoiceField(
        queryset=Manufacturer.objects.all(),
        to_field_name='name',
        required=True,
        help_text='Hardware manufacturer.',
    )
    model_name = forms.CharField(
        required=True,
        help_text='Model of this device/module/rack type. See "Import settings" for more info.',
    )
    part_number = forms.CharField(
        required=False,
        help_text='Discrete part number for model. Only used if creating new model.',
    )
    model_description = forms.CharField(
        required=False,
        help_text='Description for model. Only used if creating new model.',
    )
    model_comments = forms.CharField(
        required=False,
        help_text='Comments for model. Only used if creating new model.',
    )
    status = CSVChoiceField(
        choices=AssetStatusChoices,
        help_text='Asset lifecycle status.',
    )
    role = CSVModelChoiceField(
        queryset=AssetRole.objects.all(),
        to_field_name='name',
        required=False,
        help_text='Role assigned to this asset. It must exist before import.',
    )
    storage_site = CSVModelChoiceField(
        queryset=Site.objects.all(),
        to_field_name='name',
        help_text='Site that contains storage_location asset will be stored in.',
        required=False,
    )
    storage_location = CSVModelChoiceField(
        queryset=Location.objects.all(),
        to_field_name='name',
        help_text='Location where is this asset stored when not in use. It must exist before import.',
        required=False,
    )
    owning_tenant = CSVModelChoiceField(
        queryset=Tenant.objects.all(),
        to_field_name='name',
        help_text='Tenant that owns this asset. It must exist before import.',
        required=False,
    )
    tenant = CSVModelChoiceField(
        queryset=Tenant.objects.all(),
        to_field_name='name',
        help_text='Tenant using this asset. See "Import settings" for more info.',
        required=False,
    )
    contact = CSVModelChoiceField(
        queryset=Contact.objects.all(),
        to_field_name='name',
        help_text='Contact using this asset. It must exist before import.',
        required=False,
    )

    class Meta:
        model = Asset
        fields = (
            'name',
            'asset_tag',
            'serial',
            'status',
            'role',
            'description',
            'hardware_kind',
            'manufacturer',
            'model_name',
            'part_number',
            'model_description',
            'model_comments',
            'storage_site',
            'storage_location',
            'owning_tenant',
            'owner',
            'comments',
            'tenant',
            'contact',
            'tags',
        )

    def clean_model_name(self):
        hardware_kind = self.cleaned_data.get('hardware_kind')
        manufacturer = self.cleaned_data.get('manufacturer')
        model = self.cleaned_data.get('model_name')
        if not hardware_kind or not manufacturer:
            # clean on manufacturer or hardware_kind already raises
            return None
        if hardware_kind == 'device':
            hardware_class = DeviceType
        elif hardware_kind == 'module':
            hardware_class = ModuleType
        elif hardware_kind == 'rack':
            hardware_class = RackType
        try:
            hardware_type = self.restrict(hardware_class.objects.all()).get(
                manufacturer=manufacturer, model=model
            )
        except ObjectDoesNotExist:
            raise forms.ValidationError(
                f'Hardware type not found: "{hardware_kind}", "{manufacturer}", "{model}"'
            )
        setattr(self.instance, f'{hardware_kind}_type', hardware_type)
        return hardware_type

    def __init__(self, data=None, *args, **kwargs):
        super().__init__(data, *args, **kwargs)

        if data:
            # filter storage_location queryset on selected storage_site
            params = self.related_filter(
                'site', 'storage_site', data.get('storage_site')
            )
            self.fields['storage_location'].queryset = self.fields[
                'storage_location'
            ].queryset.filter(**params)

    def _clean_fields(self):
        """
        _clean_fields is the first step where form cleanup and validation takes place.
        We use this point to analyze CSV data and create related objects if needed.
        Last we call super()._clean_fields and form validation continues as usual.
        """
        self._create_related_objects()
        return super()._clean_fields()

    def _get_validation_exclusions(self):
        """
        Form's validate_unique calls this method to determine what atributes to
        exclude from uniqness check. Parent method excludes any fields that are
        not present on form. In our case we have model_name field we assign to
        device_type, module_type or rack_type dynamically.
        So we remove those fields from exclusions.
        """
        exclude = super()._get_validation_exclusions()
        exclude.remove('device_type')
        exclude.remove('module_type')
        exclude.remove('rack_type')
        return exclude

    def _create_related_objects(self):
        """
        Create missing related objects (DeviceType, Tenant...). Based on plugin
        settings.
        On exceptions we add to form errors so user gets correct feedback that
        something is wrong.
        """
        hardware_types = {
            'device': ('asset_import_create_device_type', DeviceType, True),
            'module': ('asset_import_create_module_type', ModuleType, False),
            'rack': ('asset_import_create_rack_type', RackType, True),
        }
        try:
            # handle creating related resources if they don't exist and enabled in settings
            hardware_kind = self.data.get('hardware_kind')
            model_name = self.data.get('model_name')
            if hardware_kind in hardware_types and model_name:
                setting, hardware_class, has_slug = hardware_types[hardware_kind]
                manufacturer = None
                if get_plugin_setting(setting) and self.data.get('manufacturer'):
                    manufacturer = self._get_or_create_related('manufacturer')
                if manufacturer is not None:
                    defaults = {
                        'manufacturer': manufacturer,
                        'model': model_name,
                        'description': self._get_clean_value('model_description'),
                        'comments': self._get_clean_value('model_comments'),
                    }
                    if has_slug:
                        defaults['slug'] = slugify(model_name)
                    if hardware_class is not RackType:
                        defaults['part_number'] = self._get_clean_value('part_number')
                    self._get_or_create(
                        'model_name',
                        hardware_class,
                        {'manufacturer': manufacturer, 'model__iexact': model_name},
                        defaults,
                    )
            if get_plugin_setting('asset_import_create_tenant') and self.data.get(
                'tenant'
            ):
                self._get_or_create_related('tenant')
            if get_plugin_setting('asset_import_create_tenant') and self.data.get(
                'owning_tenant'
            ):
                self._get_or_create_related('owning_tenant')
        except forms.ValidationError:
            # ValidationErrors are raised by _clean_fields() method
            # this will be called later in the code and will be bound
            # to correct field. So we skiup this kinds of errors here.
            pass
        except Exception as e:
            # any other errors we add to non-field specific form errors
            self.add_error(None, e)

    def _get_or_create_related(self, field_name):
        """
        Create instance of related object if it doesn't exist.
        Supports specifiying related object by name or slug.
        """
        klass = self.fields[field_name].queryset.model
        # user could have specified alternative field (tenant name or tenant slug)
        to_field_name = self.fields[field_name].to_field_name
        # create sensible default data if we'll need to create object
        instance_defaults = {
            'name': self.data.get(field_name),
            'slug': slugify(self.data.get(field_name)),
        }
        # whatever field was in import data is used as is
        instance_defaults.update({to_field_name: self.data.get(field_name)})
        return self._get_or_create(
            field_name,
            klass,
            # filter on field specified in column header
            {to_field_name + '__iexact': self.data.get(field_name)},
            instance_defaults,
        )

    def _get_or_create(self, field_name, model, lookup, defaults):
        """
        Return the object of `model` that matches `lookup`, or create it from
        `defaults` if there is none, with the permissions of the importing user
        (see ImportUserMixin): an existing object only if the user may view it,
        a new one only if the user may add it. Otherwise nothing is created and
        None is returned: the validation of `field_name` then reports the object
        as not found. A missing permission is reported for `field_name`.
        """
        existing = model.objects.filter(**lookup)
        if existing.exists():
            # an object that the user may not view is not created again
            return self.restrict(existing).first()

        user = self.get_import_user()
        if user is not None:
            permission = get_permission_for_model(model, 'add')
            if not user.has_perm(permission):
                self.add_error(
                    field_name,
                    f'Permission {permission} is required to create '
                    f'{model._meta.verbose_name} "{self.data.get(field_name)}".',
                )
                return None

        instance = model.objects.create(**defaults)
        # object-level permissions (constraints of the add permission); the
        # import fails because of the error, which deletes the object again
        if (
            user is not None
            and not self.restrict(model.objects.filter(pk=instance.pk), 'add').exists()
        ):
            self.add_error(field_name, PermissionsViolation.message)
            return None
        return instance

    def _get_clean_value(self, field_name):
        """
        Returns cleaned value for a given field from self.data
        Used when creating additional related objects on import, since the values
        are otherwise not validated by forms.
        Used for DateTime, Boolean and similar fields. If used on ModelField and
        instance does not exist it raises Exception but no feedback is given to user.
        """
        try:
            return self.base_fields[field_name].clean(self.data.get(field_name))
        except forms.ValidationError as e:
            self.add_error(field_name, e)
            raise


#
# Cable assembly ends
#


class AssetModuleEndImportForm(ImportUserMixin, NetBoxModelImportForm):
    asset = CSVModelChoiceField(
        queryset=Asset.objects.all(),
        to_field_name='id',
        help_text='ID of the cable assembly asset.',
    )
    device = CSVModelChoiceField(
        queryset=Device.objects.all(),
        to_field_name='name',
        help_text='Device in which the end is installed.',
    )
    module_bay = CSVModelChoiceField(
        queryset=ModuleBay.objects.all(),
        to_field_name='name',
        help_text='Module bay of the device in which the end is installed. '
        'A module must be installed in the bay.',
    )

    class Meta:
        model = AssetModuleEnd
        fields = ('asset', 'device', 'module_bay', 'label', 'is_primary', 'tags')

    def __init__(self, data=None, *args, **kwargs):
        super().__init__(data, *args, **kwargs)

        if data:
            # limit module_bay queryset to the selected device
            params = self.related_filter('device', 'device', data.get('device'))
            self.fields['module_bay'].queryset = self.fields[
                'module_bay'
            ].queryset.filter(**params)

    def clean(self):
        super().clean()
        module_bay = self.cleaned_data.get('module_bay')
        if module_bay is not None:
            try:
                self.instance.module = module_bay.installed_module
            except Module.DoesNotExist:
                raise forms.ValidationError(
                    {
                        'module_bay': f'No module is installed in module bay {module_bay}.'
                    }
                )
        return self.cleaned_data
